"""Hybrid search: pgvector cosine and Postgres full text, merged by reciprocal rank fusion."""

import datetime as dt
import re
from dataclasses import dataclass

from sqlalchemy import func, select

from backend.db.models import ChunkRow, SourceRow
from backend.db.session import session_scope
from backend.safety.pii import SafeText
from backend.sources.embed import embed

CANDIDATES = 20


@dataclass(frozen=True)
class Chunk:
    id: int
    source_url: str
    title: str
    scheme_id: str | None
    section: str
    text: str
    last_checked_at: dt.date


def _chunk(row: ChunkRow, source: SourceRow) -> Chunk:
    return Chunk(
        row.id, source.url, source.title, row.scheme_id, row.section, row.text, source.last_checked_at
    )


# On real scheme pages the figure asked about can rank 10th-12th behind general definitions.
RESULTS = 12


class Index:
    def search(self, query: SafeText, scheme_id: str | None, k: int = RESULTS) -> list[Chunk]:
        """Scheme chunks plus general pages. Without a scheme, general pages only."""
        if not isinstance(query, SafeText):
            raise TypeError("search queries must be SafeText")
        scope = ChunkRow.scheme_id.is_(None)
        if scheme_id:
            scope = scope | (ChunkRow.scheme_id == scheme_id)
        words = sorted(set(re.findall(r"[a-z0-9]+", query.lower())))
        with session_scope() as s:
            distance = ChunkRow.embedding.cosine_distance(embed([query])[0])
            nearest = select(ChunkRow.id).order_by(distance).limit(CANDIDATES)
            rankings = [s.scalars(nearest.where(scope)).all()]
            if scheme_id:  # a third vote for the scheme's own pages over general explanations
                rankings.append(s.scalars(nearest.where(ChunkRow.scheme_id == scheme_id)).all())
            if words:
                document = func.to_tsvector("english", ChunkRow.section + " " + ChunkRow.text)
                terms = func.to_tsquery("english", " | ".join(words))
                rankings.append(
                    s.scalars(
                        select(ChunkRow.id)
                        .where(scope, document.op("@@")(terms))
                        .order_by(func.ts_rank_cd(document, terms).desc(), ChunkRow.id)
                        .limit(CANDIDATES)
                    ).all()
                )
            scores: dict[int, float] = {}
            for ranking in rankings:
                for rank, chunk_id in enumerate(ranking, start=1):
                    scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (60 + rank)
            rows = {
                row.id: (row, source)
                for row, source in s.execute(
                    select(ChunkRow, SourceRow).join(SourceRow).where(ChunkRow.id.in_(scores))
                )
            }
            # On a tied score the scheme's own page beats a general one.
            ordered = sorted(scores, key=lambda i: (-scores[i], rows[i][0].scheme_id is None, i))
            return [_chunk(*rows[i]) for i in ordered[:k]]

    def get(self, chunk_id: int) -> Chunk | None:
        with session_scope() as s:
            found = s.execute(
                select(ChunkRow, SourceRow).join(SourceRow).where(ChunkRow.id == chunk_id)
            ).first()
            return _chunk(*found) if found else None

    def source_date(self, url: str) -> dt.date | None:
        with session_scope() as s:
            return s.scalar(select(SourceRow.last_checked_at).where(SourceRow.url == url))
