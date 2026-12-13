"""The model names themes and tags reviews; code checks ids, counts and ranks."""

from collections import Counter

import yaml
from pydantic import BaseModel

from backend.db.models import Review
from backend.llm import prompts
from backend.llm.client import LLMClient
from backend.safety.pii import SafeText, join, scrub, tagged
from backend.settings import CONFIG_DIR, get_limits
from backend.sources.allowlist import scheme_catalog, scheme_names
from backend.types import FactType

UNCLASSIFIED = "unclassified"
SAMPLE_SIZE = 200


class ThemeSpec(BaseModel):
    label: str
    description: str


class ThemeList(BaseModel):
    themes: list[ThemeSpec]


class Assignment(BaseModel):
    review_id: int
    label: str


class Assignments(BaseModel):
    assignments: list[Assignment]


class Confusion(BaseModel):
    summary: str
    fact_type: FactType
    scheme_id: str | None
    review_ids: list[int]


def _sample(reviews: list[Review]) -> list[Review]:
    if len(reviews) <= SAMPLE_SIZE:
        return reviews
    step = len(reviews) / SAMPLE_SIZE
    return [reviews[int(i * step)] for i in range(SAMPLE_SIZE)]


def _tags(reviews: list[Review]) -> list[SafeText]:
    return [tagged("review", r.safe_text, id=r.id) for r in reviews]


def propose_themes(reviews: list[Review], llm: LLMClient) -> list[ThemeSpec]:
    if not reviews:
        return []
    suggested = yaml.safe_load((CONFIG_DIR / "themes.yaml").read_text(encoding="utf-8"))
    result = llm.complete(
        task="propose_themes",
        system=prompts.THEMES,
        prompt=join([tagged("suggested", scrub(", ".join(suggested)).text), *_tags(_sample(reviews))]),
        schema=ThemeList,
        effort="medium",
    )
    unique: dict[str, ThemeSpec] = {}
    for theme in result.themes:
        key = theme.label.strip().lower()
        if key and key != UNCLASSIFIED:
            unique.setdefault(key, theme)
    return list(unique.values())[: get_limits().themes_max]


def assign(
    reviews: list[Review], themes: list[ThemeSpec], llm: LLMClient, batch_size: int = 50
) -> dict[int, str]:
    result = {r.id: UNCLASSIFIED for r in reviews}
    if not themes:
        return result
    labels = {t.label.strip().lower(): t.label for t in themes}
    catalog = tagged("themes", scrub("\n".join(f"{t.label}: {t.description}" for t in themes)).text)
    for start in range(0, len(reviews), batch_size):
        batch = reviews[start : start + batch_size]
        reply = llm.complete(
            task="assign",
            system=prompts.ASSIGN,
            prompt=join([catalog, *_tags(batch)]),
            schema=Assignments,
            effort="low",
        )
        waiting = {r.id for r in batch}
        for item in reply.assignments:
            if item.review_id in waiting:
                waiting.discard(item.review_id)  # the first answer for a review wins
                result[item.review_id] = labels.get(item.label.strip().lower(), UNCLASSIFIED)
    return result


def top_themes(assignments: dict[int, str]) -> list[tuple[str, int]]:
    counts = Counter(label for label in assignments.values() if label != UNCLASSIFIED)
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[: get_limits().top_themes]


def find_confusion(reviews: list[Review], llm: LLMClient) -> Confusion | None:
    if not reviews:
        return None
    result = llm.complete(
        task="confusion",
        system=prompts.CONFUSION,
        prompt=join([tagged("schemes", scheme_catalog()), *_tags(_sample(reviews))]),
        schema=Confusion,
        effort="medium",
    )
    known = {r.id for r in reviews}
    result.review_ids = list(dict.fromkeys(i for i in result.review_ids if i in known))
    if not result.review_ids or not result.summary.strip():
        return None
    if result.scheme_id not in scheme_names():
        result.scheme_id = None
    return result
