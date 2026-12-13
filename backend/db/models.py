"""Schema (architecture 11). Columns holding user-derived text accept only scrubbed text."""

import datetime as dt
import re

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy import text as sql_text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import DateTime, TypeDecorator

from backend.safety.pii import SafeText, from_storage, scrub

EMBEDDING_DIM = 384
_URL = re.compile(r"https?://\S+")


class SafeTextType(TypeDecorator):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, SafeText):
            raise TypeError("only SafeText may be stored in this column; call scrub() first")
        return str(value)

    def process_result_value(self, value, dialect):
        return None if value is None else from_storage(value)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


class SafeJSONType(TypeDecorator):
    """JSON whose every string is free of PII. Links are skipped: they are allowlisted."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value, dialect):
        for item in _strings(value):
            if scrub(_URL.sub(" ", item)).findings:
                raise TypeError("JSON column contains unscrubbed text")
        return value


class Base(DeclarativeBase):
    type_annotation_map = {dt.datetime: DateTime(timezone=True)}


def _id() -> Mapped[int]:
    return mapped_column(primary_key=True)


class SourceRow(Base):
    __tablename__ = "sources"
    id: Mapped[int] = _id()
    url: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    publisher: Mapped[str] = mapped_column(Text)
    scheme_id: Mapped[str | None] = mapped_column(String(64))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    last_checked_at: Mapped[dt.date | None]
    status: Mapped[str] = mapped_column(String(16), default="new")


class ChunkRow(Base):
    __tablename__ = "chunks"
    id: Mapped[int] = _id()
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    scheme_id: Mapped[str | None] = mapped_column(String(64), index=True)
    section: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(SafeTextType)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    content_hash: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    __table_args__ = (
        Index(
            "ix_chunks_fts",
            sql_text("to_tsvector('english', section || ' ' || text)"),
            postgresql_using="gin",
        ),
    )


class Review(Base):
    __tablename__ = "reviews"
    id: Mapped[int] = _id()
    rating: Mapped[int]
    date: Mapped[dt.date] = mapped_column(index=True)
    app_version: Mapped[str | None] = mapped_column(SafeTextType)
    safe_text: Mapped[str] = mapped_column(SafeTextType)
    redacted: Mapped[bool]
    upload_id: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)


class Theme(Base):
    __tablename__ = "themes"
    id: Mapped[int] = _id()
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), index=True)
    label: Mapped[str] = mapped_column(SafeTextType)
    description: Mapped[str] = mapped_column(SafeTextType)
    review_count: Mapped[int] = mapped_column(default=0)
    rank: Mapped[int | None]


class ThemeReview(Base):
    __tablename__ = "theme_reviews"
    id: Mapped[int] = _id()
    theme_id: Mapped[int] = mapped_column(ForeignKey("themes.id"), index=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("reviews.id"), index=True)
    __table_args__ = (UniqueConstraint("theme_id", "review_id"),)


class Pulse(Base):
    __tablename__ = "pulses"
    id: Mapped[int] = _id()
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), index=True)
    version: Mapped[int]
    content: Mapped[str] = mapped_column(SafeTextType)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    quote_review_ids: Mapped[list] = mapped_column(JSON, default=list)
    flags: Mapped[list] = mapped_column(SafeJSONType, default=list)


class Explainer(Base):
    __tablename__ = "explainers"
    id: Mapped[int] = _id()
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), index=True)
    version: Mapped[int] = mapped_column(default=1)
    content: Mapped[str] = mapped_column(SafeTextType)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    fact_type: Mapped[str] = mapped_column(String(32))
    scheme_id: Mapped[str | None] = mapped_column(String(64))
    topic: Mapped[str] = mapped_column(SafeTextType)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    reuse_count: Mapped[int] = mapped_column(default=0)


class ExplainerBullet(Base):
    __tablename__ = "explainer_bullets"
    id: Mapped[int] = _id()
    explainer_id: Mapped[int] = mapped_column(ForeignKey("explainers.id"), index=True)
    position: Mapped[int]
    text: Mapped[str] = mapped_column(SafeTextType)
    source_url: Mapped[str] = mapped_column(Text)
    chunk_id: Mapped[int]


class Question(Base):
    __tablename__ = "questions"
    id: Mapped[int] = _id()
    safe_text: Mapped[str] = mapped_column(SafeTextType)
    findings: Mapped[dict] = mapped_column(JSON, default=dict)
    intent: Mapped[str | None] = mapped_column(String(32))
    scheme_id: Mapped[str | None] = mapped_column(String(64))
    fact_type: Mapped[str | None] = mapped_column(String(32))
    confidence: Mapped[float | None]
    received_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    status: Mapped[str] = mapped_column(String(16), default="processing")
    group_key: Mapped[str | None] = mapped_column(String(128), index=True)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    error: Mapped[str | None] = mapped_column(SafeTextType)


class Draft(Base):
    __tablename__ = "drafts"
    id: Mapped[int] = _id()
    question_id: Mapped[int] = mapped_column(ForeignKey("questions.id"), index=True)
    version: Mapped[int] = mapped_column(default=1)
    kind: Mapped[str] = mapped_column(String(16))
    body: Mapped[str] = mapped_column(SafeTextType)
    citation_url: Mapped[str] = mapped_column(Text)
    footer_date: Mapped[dt.date | None]
    routing_note: Mapped[dict] = mapped_column(SafeJSONType)
    flags: Mapped[list] = mapped_column(SafeJSONType)
    status: Mapped[str] = mapped_column(String(16), default="pending")


class Claim(Base):
    __tablename__ = "claims"
    id: Mapped[int] = _id()
    artifact_type: Mapped[str] = mapped_column(String(16))
    artifact_id: Mapped[int] = mapped_column(index=True)
    text: Mapped[str] = mapped_column(SafeTextType)
    chunk_id: Mapped[int]
    source_url: Mapped[str] = mapped_column(Text)


class Action(Base):
    __tablename__ = "actions"
    id: Mapped[int] = _id()
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), index=True)
    type: Mapped[str] = mapped_column(String(32))
    target: Mapped[str] = mapped_column(Text)  # configured destination, never user input
    payload: Mapped[dict] = mapped_column(SafeJSONType)
    payload_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    result_ref: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(SafeTextType)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = _id()
    iso_week: Mapped[str] = mapped_column(String(8), index=True)
    version: Mapped[int] = mapped_column(default=1)
    step: Mapped[str] = mapped_column(String(16), default="")
    status: Mapped[str] = mapped_column(String(16), default="running")
    error: Mapped[str | None] = mapped_column(SafeTextType)
    steps: Mapped[dict] = mapped_column(SafeJSONType, default=dict)
    data: Mapped[dict] = mapped_column(SafeJSONType, default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    __table_args__ = (UniqueConstraint("iso_week", "version"),)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = _id()
    actor: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str] = mapped_column(String(64))
    before_hash: Mapped[str | None] = mapped_column(String(64))
    after_hash: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
