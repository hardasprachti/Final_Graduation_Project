import re

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.actions.service import on_content_approved, refresh_actions
from backend.api.auth import require_user
from backend.db import models
from backend.db.repo import audit
from backend.db.session import session_scope
from backend.safety.pii import scrub
from backend.safety.validators import count_words, find_banned_phrases
from backend.settings import get_limits
from backend.sources.allowlist import is_allowed
from backend.weekly.ingest import ingest_csv
from backend.weekly.pulse import BLOCKING_FLAGS

router = APIRouter(dependencies=[Depends(require_user)])
MAX_UPLOAD = 10_000_000


class PulseEdit(BaseModel):
    content: str = Field(min_length=1, max_length=5000)


@router.post("/reviews/upload")
def upload_reviews(file: UploadFile):
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "the file is larger than 10 MB")
    with session_scope() as s:
        result = ingest_csv(s, data)
    if result.errors:
        raise HTTPException(422, result.errors)
    return {"upload_id": result.upload_id, "stored": result.stored, "skipped": result.skipped}


def _pulse_view(s, pulse: models.Pulse) -> dict:
    run = s.get_one(models.Run, pulse.run_id)
    themes = s.scalars(
        select(models.Theme)
        .where(models.Theme.run_id == pulse.run_id)
        .order_by(models.Theme.rank.asc().nulls_last(), models.Theme.review_count.desc())
    )
    return {
        "id": pulse.id,
        "run_id": pulse.run_id,
        "iso_week": run.iso_week,
        "version": pulse.version,
        "status": pulse.status,
        "content": pulse.content,
        "flags": pulse.flags,
        "words": count_words(pulse.content),
        "quote_review_ids": pulse.quote_review_ids,
        "themes": [
            {
                "id": t.id,
                "label": t.label,
                "description": t.description,
                "review_count": t.review_count,
                "rank": t.rank,
            }
            for t in themes
        ],
    }


@router.get("/pulses")
def list_pulses():
    with session_scope() as s:
        rows = s.execute(
            select(models.Pulse, models.Run.iso_week).join(models.Run).order_by(models.Pulse.id.desc())
        )
        return [
            {"id": p.id, "iso_week": week, "version": p.version, "status": p.status} for p, week in rows
        ]


@router.get("/pulses/{pulse_id}")
def get_pulse(pulse_id: int):
    with session_scope() as s:
        return _pulse_view(s, s.get_one(models.Pulse, pulse_id))


@router.get("/themes/{theme_id}/reviews")
def theme_reviews(theme_id: int):
    with session_scope() as s:
        s.get_one(models.Theme, theme_id)
        reviews = s.scalars(
            select(models.Review)
            .join(models.ThemeReview, models.ThemeReview.review_id == models.Review.id)
            .where(models.ThemeReview.theme_id == theme_id)
            .order_by(models.Review.date.desc(), models.Review.id)
        )
        return [
            {
                "id": r.id,
                "rating": r.rating,
                "date": r.date,
                "app_version": r.app_version,
                "text": r.safe_text,
            }
            for r in reviews
        ]


def _current(s, pulse_id: int) -> models.Pulse:
    pulse = s.get_one(models.Pulse, pulse_id)
    if pulse.status == "superseded":
        raise HTTPException(409, "a newer run replaced this pulse")
    return pulse


def _check_length(content: str) -> None:
    if count_words(content) > get_limits().pulse_max_words:
        raise HTTPException(422, f"the pulse is limited to {get_limits().pulse_max_words} words")


@router.post("/pulses/{pulse_id}/approve")
def approve_pulse(pulse_id: int):
    with session_scope() as s:
        pulse = _current(s, pulse_id)
        _check_length(pulse.content)
        if blocking := BLOCKING_FLAGS & set(pulse.flags):
            raise HTTPException(422, f"fix before approving: {', '.join(sorted(blocking))}")
        audit(s, "user", f"pulses:{pulse.id}", {"status": pulse.status}, {"status": "approved"})
        pulse.status = "approved"
        on_content_approved(s, pulse.run_id)
        return _pulse_view(s, pulse)


@router.post("/pulses/{pulse_id}/edit")
def edit_pulse(pulse_id: int, edit: PulseEdit):
    checked = scrub(edit.content.strip())
    if checked.findings:
        raise HTTPException(422, "the text contains personal data")
    _check_length(checked.text)
    links = re.findall(r"(?:https?://|www\.)\S+", checked.text)
    if any(not is_allowed(link.rstrip(".,)")) for link in links):
        raise HTTPException(422, "only allowlisted links are permitted")
    with session_scope() as s:
        pulse = _current(s, pulse_id)
        audit(s, "user", f"pulses:{pulse.id}", {"content": pulse.content}, {"content": checked.text})
        pulse.content = checked.text
        pulse.flags = [flag for flag in pulse.flags if flag not in BLOCKING_FLAGS]
        refresh_actions(s, pulse.run_id)
        own_words = "\n".join(x for x in checked.text.split("\n") if not x.startswith('- "'))
        warnings = [f"banned phrase: {phrase}" for phrase in find_banned_phrases(own_words)]
        return {**_pulse_view(s, pulse), "warnings": warnings}
