from fastapi import APIRouter, Depends
from sqlalchemy import select

from backend.api.auth import require_user
from backend.db import models
from backend.db.session import session_scope

router = APIRouter(dependencies=[Depends(require_user)])


@router.get("/sources")
def list_sources():
    with session_scope() as s:
        return [
            {
                "url": r.url,
                "title": r.title,
                "publisher": r.publisher,
                "scheme_id": r.scheme_id,
                "last_checked_at": r.last_checked_at,
                "status": r.status,
            }
            for r in s.scalars(select(models.SourceRow).order_by(models.SourceRow.id))
        ]


@router.get("/claims")
def list_claims():
    with session_scope() as s:
        dates = dict(s.execute(select(models.SourceRow.url, models.SourceRow.last_checked_at)).all())
        edited = set(s.scalars(select(models.Draft.id).where(models.Draft.version > 1)))
        claims = s.scalars(select(models.Claim).order_by(models.Claim.id.desc()).limit(500))
        return [
            {
                "id": c.id,
                "artifact_type": c.artifact_type,
                "artifact_id": c.artifact_id,
                "text": c.text,
                "source_url": c.source_url,
                "last_checked_at": dates.get(c.source_url),
                "edited": c.artifact_type == "draft" and c.artifact_id in edited,
            }
            for c in claims
        ]
