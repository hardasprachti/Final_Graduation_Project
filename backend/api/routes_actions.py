from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.actions.service import ApprovalError, approve_and_execute, reject
from backend.api.auth import require_user
from backend.api.deps import get_gateway
from backend.db import models
from backend.db.repo import audit
from backend.db.session import session_scope

router = APIRouter(dependencies=[Depends(require_user)])


class Approval(BaseModel):
    payload_hash: str = Field(max_length=64)


def _view(a: models.Action) -> dict:
    return {
        "id": a.id,
        "run_id": a.run_id,
        "type": a.type,
        "target": a.target,
        "payload": a.payload,
        "payload_hash": a.payload_hash,
        "status": a.status,
        "result_ref": a.result_ref,
        "error": a.error,
    }


@router.get("/actions")
def list_actions():
    with session_scope() as s:
        return [_view(a) for a in s.scalars(select(models.Action).order_by(models.Action.id))]


@router.post("/actions/{action_id}/approve")
def approve_action(action_id: int, approval: Approval, gateway=Depends(get_gateway)):
    with session_scope() as s:
        try:
            status = approve_and_execute(s, action_id, approval.payload_hash, gateway)
        except ApprovalError as error:
            raise HTTPException(409, str(error)) from None
        audit(s, "user", f"actions:{action_id}", None, {"status": status})
        return _view(s.get_one(models.Action, action_id))


@router.post("/actions/{action_id}/reject")
def reject_action(action_id: int):
    with session_scope() as s:
        try:
            reject(s, action_id)
        except ApprovalError as error:
            raise HTTPException(409, str(error)) from None
        audit(s, "user", f"actions:{action_id}", None, {"status": "rejected"})
        return _view(s.get_one(models.Action, action_id))
