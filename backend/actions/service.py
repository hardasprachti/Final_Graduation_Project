"""The approval gate (invariant I4). The only code that calls the gateway."""

import hashlib
import json
import logging

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.actions.gateway import WorkspaceGateway
from backend.db import models
from backend.safety.pii import scrub
from backend.settings import get_settings
from backend.weekly.pulse import BLOCKING_FLAGS

log = logging.getLogger(__name__)
APPEND_PULSE = "gdoc_append_pulse"
APPEND_EXPLAINER = "gdoc_append_explainer"
CREATE_DRAFT = "gmail_create_draft"
UNEXECUTED = ("pending", "approved")


class ApprovalError(Exception):
    pass


def payload_hash(type: str, target: str, payload: dict) -> str:
    canonical = json.dumps({"type": type, "target": target, "payload": payload}, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _pulse(s: Session, run_id: int) -> models.Pulse | None:
    return s.scalars(select(models.Pulse).where(models.Pulse.run_id == run_id)).first()


def _explainer(s: Session, run_id: int) -> models.Explainer | None:
    return s.scalars(
        select(models.Explainer)
        .where(models.Explainer.run_id == run_id, models.Explainer.status.in_(["draft", "active"]))
        .order_by(models.Explainer.id.desc())
    ).first()


def _explainer_text(s: Session, explainer: models.Explainer) -> str:
    bullets = s.scalars(
        select(models.ExplainerBullet)
        .where(models.ExplainerBullet.explainer_id == explainer.id)
        .order_by(models.ExplainerBullet.position)
    )
    return "\n".join(["Explainer", *(f"- {b.text} ({b.source_url})" for b in bullets)])


def _build(s: Session, run_id: int) -> dict[str, tuple[str, dict]]:
    """type -> (target, payload) for every write the run's approved content allows."""
    settings = get_settings()
    pulse, explainer = _pulse(s, run_id), _explainer(s, run_id)
    pulse_ready = pulse is not None and pulse.status == "approved" and not BLOCKING_FLAGS & set(pulse.flags)
    explainer_ready = explainer is not None and explainer.status == "active"
    built = {}
    if pulse_ready:
        built[APPEND_PULSE] = (settings.google_doc_id, {"text": f"{pulse.content}\n"})
    if explainer_ready:
        built[APPEND_EXPLAINER] = (settings.google_doc_id, {"text": f"{_explainer_text(s, explainer)}\n"})
    if pulse_ready and (explainer is None or explainer_ready):
        week = s.get_one(models.Run, run_id).iso_week
        body = [str(pulse.content), *([_explainer_text(s, explainer)] if explainer else [])]
        payload = {"subject": f"Groww weekly pulse {week}", "body": "\n\n".join(body)}
        built[CREATE_DRAFT] = (settings.pulse_recipient, payload)
    return built


def on_content_approved(s: Session, run_id: int) -> list[int]:
    """Create pending actions for newly approved content. Nothing is written here."""
    s.flush()
    existing = set(
        s.scalars(
            select(models.Action.type).where(
                models.Action.run_id == run_id, models.Action.status != "cancelled"
            )
        )
    )
    created = [
        models.Action(
            run_id=run_id,
            type=kind,
            target=target,
            payload=payload,
            payload_hash=payload_hash(kind, target, payload),
        )
        for kind, (target, payload) in _build(s, run_id).items()
        if kind not in existing
    ]
    s.add_all(created)
    s.flush()
    return [action.id for action in created]


def refresh_actions(s: Session, run_id: int) -> None:
    """After an edit: unexecuted actions take the new content and need approval again."""
    s.flush()
    built = _build(s, run_id)
    actions = s.scalars(
        select(models.Action).where(models.Action.run_id == run_id, models.Action.status.in_(UNEXECUTED))
    )
    for action in actions:
        if action.type not in built:
            action.status = "cancelled"
            continue
        target, payload = built[action.type]
        digest = payload_hash(action.type, target, payload)
        if digest != action.payload_hash:
            action.target, action.payload, action.payload_hash = target, payload, digest
            action.status = "pending"
    s.flush()


def _claim(s: Session, action_id: int, before: str, after: str, **where) -> bool:
    """One conditional update: of two concurrent callers, exactly one sees a changed row."""
    statement = update(models.Action).where(models.Action.id == action_id, models.Action.status == before)
    for column, value in where.items():
        statement = statement.where(getattr(models.Action, column) == value)
    changed = s.execute(statement.values(status=after)).rowcount == 1
    s.commit()
    return changed


def approve_and_execute(s: Session, action_id: int, seen_hash: str, gateway: WorkspaceGateway) -> str:
    action = s.get_one(models.Action, action_id)
    s.refresh(action)
    if action.status != "pending":
        return action.status
    current = payload_hash(action.type, action.target, action.payload)
    if not seen_hash == action.payload_hash == current:
        raise ApprovalError("the content changed since it was shown; reload and approve again")
    if not action.target:
        raise ApprovalError("no destination is configured for this action")
    if s.scalar(
        select(models.Action.id).where(
            models.Action.payload_hash == seen_hash, models.Action.status == "executed"
        )
    ):
        raise ApprovalError("this exact write has already been made")

    claimed = _claim(s, action_id, "pending", "approved", payload_hash=seen_hash) and _claim(
        s, action_id, "approved", "executing"
    )
    s.refresh(action)
    if not claimed:
        return action.status
    try:
        if action.type == CREATE_DRAFT:
            reference = gateway.create_draft(action.target, action.payload["subject"], action.payload["body"])
        else:
            reference = gateway.append_doc(action.target, action.payload["text"])
        action.status, action.result_ref = "executed", str(reference)
    except Exception as error:  # outcome unknown: a human checks the destination; never retried
        log.warning("action %s failed: %s", action_id, type(error).__name__)
        action.status = "failed"
        action.error = scrub(f"{type(error).__name__}: check the destination before retrying").text
    s.commit()
    return action.status


def reject(s: Session, action_id: int) -> None:
    action = s.get_one(models.Action, action_id)
    if action.status not in (*UNEXECUTED, "failed"):
        raise ApprovalError(f"an action that is {action.status} cannot be rejected")
    action.status = "rejected"
    s.flush()
