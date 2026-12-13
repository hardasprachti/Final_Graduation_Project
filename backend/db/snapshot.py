"""Row-level state hashes, used to prove an operation changed only its target."""

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.db.models import Base

Snapshot = dict[str, dict[int, str]]


def snapshot(s: Session) -> Snapshot:
    s.flush()
    return {
        table.name: dict(s.execute(text(f"SELECT id, md5(t::text) FROM {table.name} t")).all())
        for table in Base.metadata.sorted_tables
    }


def diff(a: Snapshot, b: Snapshot) -> set[tuple[str, int]]:
    return {
        (table, row_id)
        for table in a.keys() | b.keys()
        for row_id in a.get(table, {}).keys() | b.get(table, {}).keys()
        if a.get(table, {}).get(row_id) != b.get(table, {}).get(row_id)
    }
