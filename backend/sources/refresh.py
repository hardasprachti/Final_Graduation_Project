import datetime as dt
import hashlib
import logging
from dataclasses import dataclass, field

from sqlalchemy import delete, select

from backend.db.models import ChunkRow, SourceRow
from backend.db.session import session_scope
from backend.link import canonical
from backend.safety.pii import from_official_source
from backend.sources.allowlist import Source, load_allowlist
from backend.sources.chunk import chunk
from backend.sources.embed import embed
from backend.sources.fetch import fetch
from backend.sources.parse import Section, parse, strip_performance

log = logging.getLogger(__name__)


@dataclass
class RefreshReport:
    changed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def today() -> dt.date:
    return dt.date.today()


def _row(s, source: Source) -> SourceRow:
    row = s.scalar(select(SourceRow).where(SourceRow.url == source.url))
    if row is None:
        row = SourceRow(url=source.url)
        s.add(row)
    row.title, row.publisher, row.scheme_id = source.title, source.publisher, source.scheme_id
    s.flush()
    return row


def _load(source: Source) -> list[Section]:
    chunks = chunk(strip_performance(parse(source, fetch(source))))
    if not chunks:
        raise ValueError("no text extracted")
    return chunks


def _index(s, row: SourceRow, chunks: list[Section], digest: str) -> None:
    vectors = embed([f"{row.title}\n{c.heading}\n{c.text}" for c in chunks])
    s.execute(delete(ChunkRow).where(ChunkRow.source_id == row.id))
    s.add_all(
        ChunkRow(
            source_id=row.id,
            scheme_id=row.scheme_id,
            section=c.heading,
            text=from_official_source(c.text),
            embedding=vector,
            content_hash=digest,
        )
        for c, vector in zip(chunks, vectors, strict=True)
    )
    row.content_hash = digest


def refresh_all() -> RefreshReport:
    """Re-fetch every allowlisted page. A failed page keeps its old chunks and date."""
    report = RefreshReport()
    sources = load_allowlist()
    with session_scope() as s:  # pages no longer allowed must not be retrievable
        unlisted = SourceRow.url.not_in([source.url for source in sources])
        removed = s.scalars(delete(SourceRow).where(unlisted).returning(SourceRow.url)).all()
        canonical.mark_stale(s, list(removed))
    for source in sources:
        try:
            chunks = _load(source)
            digest = hashlib.sha256(
                "\x00".join(f"{c.heading}\x00{c.text}" for c in chunks).encode()
            ).hexdigest()
            with session_scope() as s:
                row = _row(s, source)
                if row.content_hash != digest:
                    _index(s, row, chunks, digest)
                    # The passages have new ids now, so whatever cited the old ones is out of date.
                    canonical.mark_stale(s, [source.url])
                    report.changed.append(source.url)
                row.last_checked_at, row.status = today(), "ok"
        except Exception as error:
            log.warning("refresh failed for %s: %s", source.url, type(error).__name__)
            report.failed.append(source.url)
            with session_scope() as s:
                _row(s, source).status = "failed"
    return report


if __name__ == "__main__":
    result = refresh_all()
    print(f"changed: {result.changed}\nfailed: {result.failed}")
    raise SystemExit(1 if result.failed else 0)
