"""Routes a question. Rules and the allowlist can overrule the model, never the reverse."""

import re

from backend.llm import prompts
from backend.llm.client import LLMClient
from backend.safety.pii import ScrubResult, is_pii_only, join, tagged
from backend.safety.scope import ScopeVerdict, check_request
from backend.sources.allowlist import scheme_catalog, scheme_names
from backend.types import Classification, FactType, Intent

_FUND_TYPES = [
    re.compile(pattern, re.I)
    for pattern in (
        r"\blarge[\s-]?cap\b|\blarge (?:and|&) mid\b",
        r"\bmid[\s-]?cap\b",
        r"\bsmall[\s-]?cap\b",
        r"\bflexi[\s-]?cap\b",
        r"\bmulti[\s-]?cap\b",
        r"\belss\b|\btax[\s-]?saver\b",
        r"\bfocused\b",
        r"\bliquid fund\b",
        r"\bbalanced advantage\b",
        r"\bindex fund\b",
    )
]


def _checked_scheme(text: str, scheme_id: str | None) -> str | None:
    """Drop a scheme that is not allowlisted or contradicts the fund type the investor named."""
    name = scheme_names().get(scheme_id or "")
    if name is None:
        return None
    named = [pattern for pattern in _FUND_TYPES if pattern.search(text)]
    if named and not any(pattern.search(name) for pattern in named):
        return None
    return scheme_id


def classify(q: ScrubResult, llm: LLMClient) -> Classification:
    if is_pii_only(q):
        return Classification(
            intent=Intent.personal_data, scheme_id=None, fact_type=FactType.other, confidence=1.0
        )
    result = llm.complete(
        task="classify",
        system=prompts.CLASSIFY,
        prompt=join([tagged("schemes", scheme_catalog()), tagged("question", q.text)]),
        schema=Classification,
        effort="low",
    )
    verdict = check_request(q.text)
    if verdict != ScopeVerdict.ALLOW:
        result.intent = Intent(verdict.value)
    result.scheme_id = _checked_scheme(q.text, result.scheme_id)
    return result
