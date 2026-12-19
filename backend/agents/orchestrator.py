"""Routes a question. Rules and the allowlist can overrule the model, never the reverse."""

import re

from backend.llm import prompts
from backend.llm.client import LLMClient
from backend.safety import fund_houses
from backend.safety.pii import ScrubResult, is_pii_only, join, tagged
from backend.safety.scope import ScopeVerdict, check_request
from backend.sources.allowlist import scheme_catalog, scheme_houses, scheme_names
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
    """Keep a scheme only if it is allowlisted and is the very fund the investor named.

    A fund of another house must never be answered with this scheme's figures. When the question
    names no house and several houses offer that kind of fund, it is ambiguous, so the investor
    is asked which fund they mean.
    """
    names = scheme_names()
    name = names.get(scheme_id or "")
    if name is None:
        return None
    houses = scheme_houses()
    own = houses[scheme_id]
    supported = set(houses.values())
    named_supported = {house for house in supported if fund_houses.named(house).search(text)}
    named_other = any(m.group().lower() not in supported for m in fund_houses.KNOWN.finditer(text))
    if own not in named_supported and (named_supported or named_other):
        return None
    named_types = [pattern for pattern in _FUND_TYPES if pattern.search(text)]
    if named_types and not any(pattern.search(name) for pattern in named_types):
        return None
    if not named_supported and named_types:
        offered_by = {
            houses[sid]
            for sid, title in names.items()
            if any(pattern.search(title) for pattern in named_types)
        }
        if len(offered_by) > 1:
            return None
    return scheme_id


def _names_unsupported_fund(text: str) -> bool:
    """The question names a fund house we carry nothing for, or a kind of fund none of its schemes is."""
    houses = scheme_houses()
    supported = set(houses.values())
    named_supported = {house for house in supported if fund_houses.named(house).search(text)}
    other_named = any(m.group().lower() not in supported for m in fund_houses.KNOWN.finditer(text))
    if other_named and not named_supported:
        return True
    named_types = [pattern for pattern in _FUND_TYPES if pattern.search(text)]
    if not named_supported or not named_types:
        return False
    return not any(
        houses[sid] in named_supported and any(pattern.search(title) for pattern in named_types)
        for sid, title in scheme_names().items()
    )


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
    if result.intent == Intent.factual_fund and result.scheme_id is None and _names_unsupported_fund(q.text):
        result.intent = Intent.out_of_scope  # "not covered", naming what was searched; not "which fund?"
    return result
