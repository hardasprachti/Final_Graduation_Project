import hashlib
import json

from sqlalchemy.orm import Session

from backend.db.models import AuditEvent


def _hash(value: dict | None) -> str | None:
    if value is None:
        return None
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def audit(s: Session, actor: str, entity: str, before: dict | None, after: dict | None) -> None:
    s.add(AuditEvent(actor=actor, entity=entity, before_hash=_hash(before), after_hash=_hash(after)))
