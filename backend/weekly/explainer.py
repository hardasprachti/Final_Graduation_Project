"""At most six facts from exactly two official pages, or no explainer at all."""

from pydantic import BaseModel

from backend.agents.rag import passage
from backend.agents.reviewer import Verdict, ungrounded_numbers
from backend.link.canonical import Bullet
from backend.llm import prompts
from backend.llm.client import LLMClient
from backend.safety.pii import join, scrub, tagged
from backend.safety.validators import find_banned_phrases
from backend.settings import get_limits
from backend.sources.allowlist import is_allowed
from backend.sources.index import Chunk, Index
from backend.weekly.themes import Confusion


class ExplainerBulletDraft(BaseModel):
    text: str
    chunk_id: int


class ExplainerDraft(BaseModel):
    bullets: list[ExplainerBulletDraft]


def _grounded(draft: ExplainerDraft, chunks: dict[int, Chunk]) -> list[Bullet]:
    bullets = []
    for item in draft.bullets:
        chunk = chunks.get(item.chunk_id)
        text = " ".join(item.text.split())
        if not text or chunk is None or not is_allowed(chunk.source_url):
            continue
        if ungrounded_numbers(text, chunk) or find_banned_phrases(text) or "http" in text:
            continue
        bullets.append(Bullet(text, chunk.source_url, chunk.id))
    return bullets


def _two_sources(bullets: list[Bullet]) -> list[Bullet] | None:
    limits = get_limits()
    urls = list(dict.fromkeys(b.source_url for b in bullets))[: limits.explainer_distinct_links]
    if len(urls) < limits.explainer_distinct_links:
        return None
    usable = [b for b in bullets if b.source_url in urls]
    kept = usable[: limits.explainer_max_bullets]
    for url in urls:  # the cut must not lose the second source
        if url not in {b.source_url for b in kept}:
            kept[-1] = next(b for b in usable if b.source_url == url)
    return kept


def build_explainer(confusion: Confusion, index: Index, llm: LLMClient) -> list[Bullet] | None:
    topic = scrub(confusion.summary).text
    chunks = {c.id: c for c in index.search(topic, confusion.scheme_id, k=12)}
    if len({c.source_url for c in chunks.values()}) < get_limits().explainer_distinct_links:
        return None
    evidence = [
        passage(c.id, join([scrub(f"{c.title} - {c.section}").text, c.text])) for c in chunks.values()
    ]
    feedback: list[str] = []
    for _ in range(1 + get_limits().weekly_max_retries):
        notes = [tagged("feedback", scrub(note).text) for note in feedback]
        draft = llm.complete(
            task="explainer",
            system=prompts.EXPLAINER,
            prompt=join([tagged("confusion", topic), *evidence, *notes]),
            schema=ExplainerDraft,
            effort="medium",
        )
        bullets = _two_sources(_grounded(draft, chunks))
        if bullets is None:
            feedback = ["Use facts from exactly two different source documents, with exact figures."]
            continue
        claims = [tagged("claim", scrub(b.text).text, chunk_id=b.chunk_id) for b in bullets]
        cited = [e for c, e in zip(chunks, evidence, strict=True) if c in {b.chunk_id for b in bullets}]
        verdict = llm.complete(
            task="review",
            system=prompts.REVIEW,
            prompt=join([*claims, *cited]),
            schema=Verdict,
            effort="medium",
        )
        if verdict.verdict != "block":
            return bullets
        feedback = verdict.reasons
    return None
