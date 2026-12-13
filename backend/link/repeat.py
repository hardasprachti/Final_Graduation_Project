"""Counts questions investors keep asking, so the weekly pulse can surface them."""

import datetime as dt
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db.models import Question
from backend.safety.pii import SafeText
from backend.settings import get_limits
from backend.sources.embed import embed
from backend.types import Classification, FactType


@dataclass
class RepeatedQuestion:
    group_key: str
    scheme_id: str | None
    fact_type: FactType
    count: int
    sample: SafeText


def _similar_group(s: Session, question_id: int, scheme_id: str | None, vector: list[float]) -> str | None:
    distance = Question.embedding.cosine_distance(vector)
    found = s.execute(
        select(Question.group_key, distance)
        .where(
            Question.id != question_id,
            Question.group_key.is_not(None),
            Question.scheme_id.is_(None) if scheme_id is None else Question.scheme_id == scheme_id,
        )
        .order_by(distance)
        .limit(1)
    ).first()
    if found and 1 - found[1] >= get_limits().similarity_min:
        return found[0]
    return None


def record(s: Session, question_id: int, c: Classification, q: SafeText, at: dt.datetime) -> str:
    vector = embed([q])[0]
    scheme = c.scheme_id or "all"
    if c.fact_type == FactType.other:
        key = _similar_group(s, question_id, c.scheme_id, vector) or f"{scheme}:other:{question_id}"
    else:
        key = f"{scheme}:{c.fact_type}"
    question = s.get_one(Question, question_id)
    question.intent, question.scheme_id, question.fact_type = c.intent, c.scheme_id, c.fact_type
    question.confidence, question.received_at = c.confidence, at
    question.group_key, question.embedding = key, vector
    s.flush()
    return key


def repeated(s: Session, as_of: dt.datetime) -> list[RepeatedQuestion]:
    limits = get_limits()
    window = (
        Question.group_key.is_not(None),
        Question.received_at > as_of - dt.timedelta(days=limits.repeat_window_days),
        Question.received_at <= as_of,
    )
    groups = s.execute(
        select(Question.group_key, func.count())
        .where(*window)
        .group_by(Question.group_key)
        .having(func.count() >= limits.repeat_threshold)
        .order_by(func.count().desc(), Question.group_key)
    ).all()
    result = []
    for key, count in groups:
        latest = s.scalars(
            select(Question)
            .where(Question.group_key == key, *window)
            .order_by(Question.received_at.desc(), Question.id.desc())
            .limit(1)
        ).one()
        fact = FactType(latest.fact_type)
        result.append(RepeatedQuestion(key, latest.scheme_id, fact, count, latest.safe_text))
    return result
