"""The weekly loop. Each step is recorded, so a failed run resumes from the failed step."""

import datetime as dt
import logging

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.db import models
from backend.db.session import session_scope
from backend.link import canonical, repeat
from backend.llm.client import LLMClient
from backend.safety.pii import join, scrub
from backend.safety.validators import count_words, find_banned_phrases
from backend.settings import get_limits
from backend.sources.index import Index
from backend.sources.refresh import refresh_all
from backend.weekly.explainer import build_explainer
from backend.weekly.ingest import load_window
from backend.weekly.pulse import BANNED_WORDING, OVER_LENGTH, build_pulse
from backend.weekly.themes import (
    Confusion,
    ThemeSpec,
    assign,
    find_confusion,
    propose_themes,
    top_themes,
)

log = logging.getLogger(__name__)
NO_EXPLAINER = "No official explainer is available for this confusion yet."
STALE_AFTER = dt.timedelta(hours=1)


def current_iso_week() -> str:
    year, week, _ = dt.date.today().isocalendar()
    return f"{year}-W{week:02d}"


def week_end(iso_week: str) -> dt.date:
    year, week = iso_week.split("-W")
    return dt.date.fromisocalendar(int(year), int(week), 7)


def _reviews(s: Session, run: models.Run) -> list[models.Review]:
    ids = run.data["review_ids"]
    return list(s.scalars(select(models.Review).where(models.Review.id.in_(ids)).order_by(models.Review.id)))


def _keep(run: models.Run, **values) -> None:
    run.data = {**run.data, **values}


def _specs(run: models.Run) -> list[ThemeSpec]:
    return [ThemeSpec(**theme) for theme in run.data["themes"]]


def _confusion(run: models.Run) -> Confusion | None:
    return Confusion(**run.data["confusion"]) if run.data["confusion"] else None


def step_refresh(s, run, llm, index):
    report = refresh_all()  # also marks explainers of changed pages stale
    _keep(run, failed_sources=report.failed)


def step_load(s, run, llm, index):
    as_of = min(dt.date.today(), week_end(run.iso_week))
    _keep(run, review_ids=[r.id for r in load_window(s, as_of)])


def step_themes(s, run, llm, index):
    _keep(run, themes=[t.model_dump() for t in propose_themes(_reviews(s, run), llm)])


def step_assign(s, run, llm, index):
    assignments = assign(_reviews(s, run), _specs(run), llm)
    _keep(run, assignments=[[review_id, label] for review_id, label in assignments.items()])


def step_rank(s, run, llm, index):
    old = select(models.Theme.id).where(models.Theme.run_id == run.id)
    s.execute(delete(models.ThemeReview).where(models.ThemeReview.theme_id.in_(old)))
    s.execute(delete(models.Theme).where(models.Theme.run_id == run.id))
    assignments = {review_id: label for review_id, label in run.data["assignments"]}
    ranks = {label: rank for rank, (label, _) in enumerate(top_themes(assignments), start=1)}
    for spec in _specs(run):
        members = [review_id for review_id, label in assignments.items() if label == spec.label]
        theme = models.Theme(
            run_id=run.id,
            label=scrub(spec.label).text,
            description=scrub(spec.description).text,
            review_count=len(members),
            rank=ranks.get(spec.label),
        )
        s.add(theme)
        s.flush()
        s.add_all(models.ThemeReview(theme_id=theme.id, review_id=member) for member in members)


def step_confusion(s, run, llm, index):
    found = find_confusion(_reviews(s, run), llm)
    _keep(run, confusion=found.model_dump(mode="json") if found else None)


def step_repeats(s, run, llm, index):
    end = week_end(run.iso_week)
    as_of = (
        dt.datetime.now(dt.UTC)
        if end >= dt.date.today()
        else dt.datetime.combine(end, dt.time.max, tzinfo=dt.UTC)
    )
    items = [
        {"scheme_id": r.scheme_id, "fact_type": str(r.fact_type), "count": r.count, "sample": str(r.sample)}
        for r in repeat.repeated(s, as_of)
    ]
    _keep(run, repeated=items)


def step_pulse(s, run, llm, index):
    ranked = s.scalars(
        select(models.Theme)
        .where(models.Theme.run_id == run.id, models.Theme.rank.is_not(None))
        .order_by(models.Theme.rank)
    )
    top = [(theme.label, theme.review_count) for theme in ranked]
    repeated = [
        repeat.RepeatedQuestion("", r["scheme_id"], r["fact_type"], r["count"], scrub(r["sample"]).text)
        for r in run.data["repeated"]
    ]
    pulse = build_pulse(top, _confusion(run), repeated, _reviews(s, run), llm)
    s.execute(delete(models.Pulse).where(models.Pulse.run_id == run.id))
    s.add(
        models.Pulse(
            run_id=run.id,
            version=run.version,
            content=pulse.content,
            quote_review_ids=pulse.quote_review_ids,
            flags=pulse.flags,
        )
    )


def _pulse_row(s: Session, run: models.Run) -> models.Pulse:
    return s.scalars(select(models.Pulse).where(models.Pulse.run_id == run.id)).one()


def step_explainer(s, run, llm, index):
    confusion = _confusion(run)
    if confusion is None:
        return
    bullets = build_explainer(confusion, index, llm)
    if not bullets:
        pulse = _pulse_row(s, run)
        pulse.content = join([pulse.content, scrub(NO_EXPLAINER).text])
        return
    explainer = canonical.create(
        s,
        run_id=run.id,
        version=run.version,
        fact_type=confusion.fact_type,
        scheme_id=confusion.scheme_id,
        topic=scrub(confusion.summary).text,
        bullets=bullets,
    )
    s.add_all(
        models.Claim(
            artifact_type="explainer",
            artifact_id=explainer.id,
            text=scrub(bullet.text).text,
            chunk_id=bullet.chunk_id,
            source_url=bullet.source_url,
        )
        for bullet in bullets
    )


def step_validate(s, run, llm, index):
    pulse = _pulse_row(s, run)
    flags = list(pulse.flags)
    if count_words(pulse.content) > get_limits().pulse_max_words and OVER_LENGTH not in flags:
        flags.append(OVER_LENGTH)
    # Quotes are verbatim user text; only the system's own wording is checked.
    own_words = "\n".join(line for line in pulse.content.split("\n") if not line.startswith('- "'))
    if find_banned_phrases(own_words):
        flags.append(BANNED_WORDING)
    pulse.flags = flags


STEPS = {
    "refresh": step_refresh,
    "load": step_load,
    "themes": step_themes,
    "assign": step_assign,
    "rank": step_rank,
    "confusion": step_confusion,
    "repeats": step_repeats,
    "pulse": step_pulse,
    "explainer": step_explainer,
    "validate": step_validate,
}


def _supersede(s: Session, iso_week: str) -> None:
    """A re-run replaces earlier versions: nothing unexecuted from them may still be written."""
    runs = select(models.Run.id).where(models.Run.iso_week == iso_week)
    for action in s.scalars(
        select(models.Action).where(
            models.Action.run_id.in_(runs), models.Action.status.in_(["pending", "approved"])
        )
    ):
        action.status = "cancelled"
    for pulse in s.scalars(select(models.Pulse).where(models.Pulse.run_id.in_(runs))):
        pulse.status = "superseded"
    for explainer in s.scalars(
        select(models.Explainer).where(
            models.Explainer.run_id.in_(runs), models.Explainer.status == "draft"
        )
    ):
        explainer.status = "retired"


def start_run(iso_week: str) -> tuple[int, bool]:
    """(run_id, should_execute). Resumes a failed run; a run already in progress is left alone."""
    week_end(iso_week)  # validates the format
    with session_scope() as s:
        latest = s.scalars(
            select(models.Run)
            .where(models.Run.iso_week == iso_week)
            .order_by(models.Run.version.desc())
            .limit(1)
        ).first()
        if latest and latest.status == "running":
            if dt.datetime.now(dt.UTC) - latest.created_at < STALE_AFTER:
                return latest.id, False
        if latest and latest.status in ("failed", "running"):
            latest.status, latest.error = "running", None
            return latest.id, True
        if latest:
            _supersede(s, iso_week)
        run = models.Run(iso_week=iso_week, version=latest.version + 1 if latest else 1)
        s.add(run)
        s.flush()
        return run.id, True


def execute_run(run_id: int, llm: LLMClient, index: Index) -> None:
    for name, step in STEPS.items():
        with session_scope() as s:
            run = s.get_one(models.Run, run_id)
            if run.steps.get(name) == "done":
                continue
            run.step = name
        try:
            with session_scope() as s:
                run = s.get_one(models.Run, run_id)
                step(s, run, llm, index)
                run.steps = {**run.steps, name: "done"}
        except Exception as error:
            log.warning("run %s failed at %s: %s", run_id, name, type(error).__name__)
            with session_scope() as s:
                run = s.get_one(models.Run, run_id)
                run.steps = {**run.steps, name: "failed"}
                run.status = "failed"
                run.error = scrub(f"{type(error).__name__}: {error}"[:300]).text
            return
    with session_scope() as s:
        s.get_one(models.Run, run_id).status = "completed"


def run_weekly(iso_week: str, llm: LLMClient, index: Index) -> int:
    run_id, should_execute = start_run(iso_week)
    if should_execute:
        execute_run(run_id, llm, index)
    return run_id
