import re

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from backend.agents.draft import Draft, render
from backend.agents.pipeline import create_question, process_question
from backend.agents.reviewer import numbers
from backend.api.auth import require_user
from backend.api.deps import get_index, get_llm
from backend.db import models
from backend.db.repo import audit
from backend.db.session import session_scope
from backend.safety.pii import scrub
from backend.safety.validators import count_sentences, find_banned_phrases
from backend.settings import get_limits
from backend.sources.allowlist import is_allowed

router = APIRouter(dependencies=[Depends(require_user)])


class QuestionIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class DraftEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str = Field(min_length=1, max_length=2000)
    citation_url: str | None = Field(default=None, max_length=500)


def draft_view(row: models.Draft) -> dict:
    shape = Draft(row.kind, row.body, row.citation_url, row.footer_date, row.routing_note, row.flags)
    return {
        "id": row.id,
        "version": row.version,
        "kind": row.kind,
        "body": row.body,
        "citation_url": row.citation_url,
        "footer_date": row.footer_date,
        "rendered": render(shape),
        "flags": row.flags,
        "routing_note": row.routing_note,
        "status": row.status,
    }


@router.get("/questions")
def list_questions():
    with session_scope() as s:
        questions = s.scalars(select(models.Question).order_by(models.Question.id.desc()).limit(200)).all()
        drafts = s.scalars(
            select(models.Draft)
            .where(models.Draft.question_id.in_([q.id for q in questions]))
            .order_by(models.Draft.id)
        ).all()
        latest = {d.question_id: draft_view(d) for d in drafts}
        return [
            {
                "id": q.id,
                "text": q.safe_text,
                "status": q.status,
                "intent": q.intent,
                "received_at": q.received_at,
                "error": q.error,
                "draft": latest.get(q.id),
            }
            for q in questions
        ]


@router.post("/questions", status_code=202)
def add_question(body: QuestionIn, tasks: BackgroundTasks, llm=Depends(get_llm), index=Depends(get_index)):
    question_id, _ = create_question(body.text)
    tasks.add_task(process_question, question_id, llm, index)
    return {"id": question_id}


def _decide(draft_id: int, status: str, allowed: tuple[str, ...]) -> dict:
    with session_scope() as s:
        draft = s.get_one(models.Draft, draft_id)
        if draft.status not in allowed:
            raise HTTPException(409, f"this draft is already {draft.status}")
        audit(s, "user", f"drafts:{draft.id}", {"status": draft.status}, {"status": status})
        draft.status = status
        return draft_view(draft)


@router.post("/drafts/{draft_id}/approve")
def approve_draft(draft_id: int):
    return _decide(draft_id, "approved", ("pending",))  # approving a reply sends nothing


@router.post("/drafts/{draft_id}/reject")
def reject_draft(draft_id: int):
    return _decide(draft_id, "rejected", ("pending", "approved"))


def _warnings(s, draft: models.Draft, body: str, index) -> list[str]:
    warnings = [f"banned phrase: {phrase}" for phrase in find_banned_phrases(body)]
    if draft.kind != "answer":
        return warnings
    claims = s.scalars(
        select(models.Claim).where(
            models.Claim.artifact_type == "draft", models.Claim.artifact_id == draft.id
        )
    )
    cited = " ".join(chunk.text for claim in claims if (chunk := index.get(claim.chunk_id)))
    if missing := sorted(numbers(body) - numbers(cited)):
        warnings.append(f"numbers not found in the cited passage: {', '.join(f'{n:g}' for n in missing)}")
    return warnings


@router.post("/drafts/{draft_id}/edit")
def edit_draft(draft_id: int, edit: DraftEdit, index=Depends(get_index)):
    """Checks this draft only. Personal data, over-length and unlisted links block the edit."""
    body = edit.body.strip()
    checked = scrub(body)
    if checked.findings:
        raise HTTPException(422, "the text contains personal data")
    if count_sentences(body) > get_limits().reply_max_sentences:
        raise HTTPException(422, f"replies are limited to {get_limits().reply_max_sentences} sentences")
    if re.search(r"https?://|www\.", body):
        raise HTTPException(422, "links are not allowed in the text; use the citation link")
    with session_scope() as s:
        draft = s.get_one(models.Draft, draft_id)
        if draft.status == "rejected":
            raise HTTPException(409, "this draft was rejected")
        url = edit.citation_url or draft.citation_url
        if not is_allowed(url):
            raise HTTPException(422, "the citation link is not on the allowlist")
        footer = draft.footer_date
        if url != draft.citation_url and (footer := index.source_date(url)) is None:
            raise HTTPException(422, "that source has never been fetched")
        warnings = _warnings(s, draft, body, index)
        audit(s, "user", f"drafts:{draft.id}", {"body": draft.body}, {"body": body})
        note = dict(draft.routing_note)
        note["previous"] = [*note.get("previous", []), str(draft.body)]
        draft.routing_note = note
        draft.body, draft.citation_url, draft.footer_date = checked.text, url, footer
        draft.version += 1
        draft.status = "pending"
        return {**draft_view(draft), "warnings": warnings}
