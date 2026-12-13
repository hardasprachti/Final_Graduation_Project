from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.api.auth import require_user, require_user_or_cron
from backend.api.deps import get_index, get_llm
from backend.db import models
from backend.db.session import session_scope
from backend.weekly.run import STEPS, current_iso_week, execute_run, start_run

router = APIRouter()


class RunIn(BaseModel):
    iso_week: str | None = Field(default=None, pattern=r"^\d{4}-W\d{2}$")


def _view(run: models.Run) -> dict:
    return {
        "id": run.id,
        "iso_week": run.iso_week,
        "version": run.version,
        "status": run.status,
        "step": run.step,
        "error": run.error,
        "created_at": run.created_at,
        "steps": [{"name": name, "status": run.steps.get(name, "pending")} for name in STEPS],
        "failed_sources": run.data.get("failed_sources", []),
    }


@router.post("/runs/weekly", status_code=202, dependencies=[Depends(require_user_or_cron)])
def start_weekly_run(
    tasks: BackgroundTasks, body: RunIn | None = None, llm=Depends(get_llm), index=Depends(get_index)
):
    try:
        run_id, should_execute = start_run((body and body.iso_week) or current_iso_week())
    except ValueError:
        raise HTTPException(422, "that is not a valid ISO week") from None
    if should_execute:
        tasks.add_task(execute_run, run_id, llm, index)
    return {"id": run_id}


@router.get("/runs", dependencies=[Depends(require_user)])
def list_runs():
    with session_scope() as s:
        return [_view(r) for r in s.scalars(select(models.Run).order_by(models.Run.id.desc()).limit(50))]


@router.get("/runs/{run_id}", dependencies=[Depends(require_user_or_cron)])
def get_run(run_id: int):
    with session_scope() as s:
        return _view(s.get_one(models.Run, run_id))
