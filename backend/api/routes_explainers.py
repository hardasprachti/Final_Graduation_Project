import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from backend.actions.service import on_content_approved, refresh_actions
from backend.api.auth import require_user
from backend.db import models
from backend.db.repo import audit
from backend.db.session import session_scope
from backend.link import canonical
from backend.link.canonical import Bullet, bullets_of
from backend.safety.pii import scrub
from backend.settings import get_limits
from backend.sources.allowlist import is_allowed

router = APIRouter(dependencies=[Depends(require_user)])


class BulletIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    source_url: str = Field(max_length=500)
    chunk_id: int


class ExplainerEdit(BaseModel):
    bullets: list[BulletIn] = Field(max_length=50)


def _check(bullets: list[Bullet]) -> None:
    limits = get_limits()
    if not 1 <= len(bullets) <= limits.explainer_max_bullets:
        raise HTTPException(422, f"an explainer has 1 to {limits.explainer_max_bullets} bullets")
    urls = {b.source_url for b in bullets}
    if len(urls) != limits.explainer_distinct_links or not all(is_allowed(url) for url in urls):
        raise HTTPException(422, f"use exactly {limits.explainer_distinct_links} distinct official links")
    for bullet in bullets:
        if scrub(bullet.text).findings:
            raise HTTPException(422, "the text contains personal data")
        if re.search(r"https?://|www\.", bullet.text):
            raise HTTPException(422, "links are not allowed inside a bullet")


def _view(s, explainer: models.Explainer) -> dict:
    return {
        "id": explainer.id,
        "run_id": explainer.run_id,
        "version": explainer.version,
        "status": explainer.status,
        "fact_type": explainer.fact_type,
        "scheme_id": explainer.scheme_id,
        "topic": explainer.topic,
        "reuse_count": explainer.reuse_count,
        "bullets": [vars(b) for b in bullets_of(s, explainer.id)],
    }


def _after_change(s, explainer: models.Explainer) -> None:
    if explainer.run_id:
        refresh_actions(s, explainer.run_id)
        on_content_approved(s, explainer.run_id)


@router.get("/explainers")
def list_explainers():
    with session_scope() as s:
        return [_view(s, e) for e in s.scalars(select(models.Explainer).order_by(models.Explainer.id.desc()))]


@router.post("/explainers/{explainer_id}/approve")
def approve_explainer(explainer_id: int):
    with session_scope() as s:
        explainer = s.get_one(models.Explainer, explainer_id)
        if explainer.status != "draft":
            raise HTTPException(409, f"this explainer is {explainer.status}")
        _check(bullets_of(s, explainer.id))
        audit(s, "user", f"explainers:{explainer.id}", {"status": "draft"}, {"status": "active"})
        canonical.approve(s, explainer.id)
        if explainer.run_id:
            on_content_approved(s, explainer.run_id)
        return _view(s, explainer)


@router.post("/explainers/{explainer_id}/edit")
def edit_explainer(explainer_id: int, edit: ExplainerEdit):
    bullets = [Bullet(b.text.strip(), b.source_url, b.chunk_id) for b in edit.bullets]
    _check(bullets)
    with session_scope() as s:
        explainer = s.get_one(models.Explainer, explainer_id)
        if explainer.status not in ("draft", "active"):
            raise HTTPException(409, f"this explainer is {explainer.status}")
        audit(
            s, "user", f"explainers:{explainer.id}",
            {"content": explainer.content}, {"content": [b.text for b in bullets]},
        )
        canonical.set_bullets(s, explainer, bullets)
        s.execute(
            delete(models.Claim).where(
                models.Claim.artifact_type == "explainer", models.Claim.artifact_id == explainer.id
            )
        )
        s.add_all(
            models.Claim(
                artifact_type="explainer",
                artifact_id=explainer.id,
                text=scrub(b.text).text,
                chunk_id=b.chunk_id,
                source_url=b.source_url,
            )
            for b in bullets
        )
        _after_change(s, explainer)
        return _view(s, explainer)


@router.post("/explainers/{explainer_id}/withdraw")
def withdraw_explainer(explainer_id: int):
    with session_scope() as s:
        explainer = s.get_one(models.Explainer, explainer_id)
        audit(s, "user", f"explainers:{explainer.id}", {"status": explainer.status}, {"status": "retired"})
        canonical.withdraw(s, explainer.id)
        _after_change(s, explainer)
        return _view(s, explainer)
