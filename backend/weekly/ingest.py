"""Reviews CSV: parsed in memory, never written to disk. Reviewer identity columns are never read."""

import codecs
import csv
import datetime as dt
import hashlib
import io
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import Review
from backend.safety.pii import app_version, scrub
from backend.settings import get_limits

COLUMNS = {
    "text": ("content", "text", "review text"),
    "rating": ("score", "rating", "star rating"),
    "date": ("at", "date", "review submit date and time"),
    "version": ("reviewcreatedversion", "appversion", "app version name"),
}
REQUIRED = ("text", "rating", "date")
MAX_ERRORS = 20


@dataclass
class IngestResult:
    upload_id: str
    stored: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


def _decode(data: bytes) -> str:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    if b"\x00" in data[:200]:
        return data.decode("utf-16-le")
    return data.decode("utf-8-sig")


def _columns(names: list[str]) -> dict[str, str]:
    by_lower = {name.strip().lower(): name for name in names}
    return {
        key: by_lower[alias]
        for key, aliases in COLUMNS.items()
        for alias in aliases
        if alias in by_lower
    }


def _parse(data: bytes, result: IngestResult) -> list[tuple[str, int, dt.date, str]]:
    try:
        reader = csv.DictReader(io.StringIO(_decode(data), newline=""))
        columns = _columns(list(reader.fieldnames or []))
        missing = [key for key in REQUIRED if key not in columns]
        if missing:
            result.errors = [
                f"missing column: {key} (accepted names: {', '.join(COLUMNS[key])})" for key in missing
            ]
            return []
        parsed = []
        for number, row in enumerate(reader, start=2):
            body = (row.get(columns["text"]) or "").strip()
            if not body:
                result.skipped += 1
                continue
            try:
                rating = int(row[columns["rating"]])
                date = dt.date.fromisoformat(row[columns["date"]].strip()[:10])
                if not 1 <= rating <= 5:
                    raise ValueError
            except (ValueError, TypeError, AttributeError):
                # The reason names the row only: cell values could be PII.
                result.errors.append(f"row {number}: rating must be 1-5 and date must start YYYY-MM-DD")
                continue
            parsed.append((body, rating, date, row.get(columns.get("version", ""), "") or ""))
    except (UnicodeError, csv.Error):
        result.errors = ["the file could not be read: it must be a UTF-8 or UTF-16 CSV"]
        return []
    result.errors = result.errors[:MAX_ERRORS]
    return parsed


def ingest_csv(s: Session, data: bytes) -> IngestResult:
    result = IngestResult(upload_id=uuid.uuid4().hex)
    parsed = _parse(data, result)
    if result.errors:
        return result  # store nothing from a malformed file
    seen: set[str] = set()
    for body, rating, date, version in parsed:
        cleaned = scrub(body)
        digest = hashlib.sha256(f"{date}|{rating}|{cleaned.text}".encode()).hexdigest()
        if digest in seen or s.scalar(select(Review.id).where(Review.content_hash == digest)):
            result.skipped += 1
            continue
        seen.add(digest)
        s.add(
            Review(
                rating=rating,
                date=date,
                app_version=app_version(version),
                safe_text=cleaned.text,
                redacted=bool(cleaned.findings),
                upload_id=result.upload_id,
                content_hash=digest,
            )
        )
        result.stored += 1
    s.flush()
    return result


def load_window(s: Session, as_of: dt.date) -> list[Review]:
    start = as_of - dt.timedelta(days=get_limits().review_window_days)
    return list(
        s.scalars(
            select(Review)
            .where(Review.date > start, Review.date <= as_of)
            .order_by(Review.date, Review.id)
        )
    )
