"""Approved explainers that the response loop reuses instead of searching."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import Explainer, ExplainerBullet
from backend.safety.pii import SafeText, scrub
from backend.settings import get_limits
from backend.sources.embed import cosine, embed
from backend.types import FactType


@dataclass
class Bullet:
    text: str
    source_url: str
    chunk_id: int


@dataclass
class CanonicalMatch:
    explainer_id: int
    bullets: list[Bullet]


def bullets_of(s: Session, explainer_id: int) -> list[Bullet]:
    rows = s.scalars(
        select(ExplainerBullet)
        .where(ExplainerBullet.explainer_id == explainer_id)
        .order_by(ExplainerBullet.position)
    )
    return [Bullet(row.text, row.source_url, row.chunk_id) for row in rows]


def set_bullets(s: Session, explainer: Explainer, bullets: list[Bullet]) -> None:
    s.query(ExplainerBullet).filter(ExplainerBullet.explainer_id == explainer.id).delete()
    safe = [scrub(b.text).text for b in bullets]
    explainer.content = scrub("\n".join(safe)).text
    s.add_all(
        ExplainerBullet(
            explainer_id=explainer.id,
            position=position,
            text=text,
            source_url=bullet.source_url,
            chunk_id=bullet.chunk_id,
        )
        for position, (bullet, text) in enumerate(zip(bullets, safe, strict=True))
    )
    s.flush()


def create(
    s: Session,
    *,
    run_id: int | None,
    version: int,
    fact_type: FactType | str,
    scheme_id: str | None,
    topic: SafeText,
    bullets: list[Bullet],
) -> Explainer:
    explainer = Explainer(
        run_id=run_id,
        version=version,
        fact_type=str(fact_type),
        scheme_id=scheme_id,
        topic=topic,
        embedding=embed([topic])[0],
        content=scrub("").text,
    )
    s.add(explainer)
    s.flush()
    set_bullets(s, explainer, bullets)
    return explainer


def find_explainer(
    s: Session, q: SafeText, scheme_id: str | None, fact_type: FactType | str
) -> CanonicalMatch | None:
    scope = Explainer.scheme_id.is_(None)
    if scheme_id:
        scope = scope | (Explainer.scheme_id == scheme_id)
    candidates = s.scalars(
        select(Explainer)
        .where(Explainer.status == "active", Explainer.fact_type == str(fact_type), scope)
        .order_by(Explainer.scheme_id.is_(None), Explainer.id.desc())
    ).all()
    if str(fact_type) == FactType.other and candidates:
        # "other" covers unrelated topics, so the question must also be about the same thing.
        vector = embed([q])[0]
        minimum = get_limits().similarity_min
        candidates = [e for e in candidates if cosine(vector, e.embedding) >= minimum]
    if not candidates:
        return None
    return CanonicalMatch(candidates[0].id, bullets_of(s, candidates[0].id))


def _same_topic(a: Explainer, b: Explainer) -> bool:
    if (a.fact_type, a.scheme_id) != (b.fact_type, b.scheme_id):
        return False
    return a.fact_type != FactType.other or cosine(a.embedding, b.embedding) >= get_limits().similarity_min


def approve(s: Session, explainer_id: int) -> None:
    explainer = s.get_one(Explainer, explainer_id)
    if explainer.status == "stale":
        raise ValueError("a source changed since this explainer was written; run the weekly loop again")
    active = select(Explainer).where(Explainer.status == "active", Explainer.id != explainer.id)
    for other in s.scalars(active):
        if _same_topic(explainer, other):
            other.status = "retired"
    explainer.status = "active"
    s.flush()


def withdraw(s: Session, explainer_id: int) -> None:
    s.get_one(Explainer, explainer_id).status = "retired"
    s.flush()


def mark_stale(s: Session, changed_urls: list[str]) -> list[int]:
    affected = s.scalars(
        select(Explainer)
        .join(ExplainerBullet, ExplainerBullet.explainer_id == Explainer.id)
        .where(Explainer.status.in_(["draft", "active"]), ExplainerBullet.source_url.in_(changed_urls))
        .distinct()
    ).all()
    for explainer in affected:
        explainer.status = "stale"
    s.flush()
    return sorted(explainer.id for explainer in affected)
