"""Deterministic scope rules. The orchestrator's classification is the second layer."""

import re
from enum import StrEnum

from backend.safety.fund_houses import ALTERNATION
from backend.safety.pii import SafeText


class ScopeVerdict(StrEnum):
    ALLOW = "allow"
    ADVICE = "advice"
    COMPARISON = "comparison"
    RETURNS = "returns"


def _rules(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns), re.I)


_FUND = rf"(?:fund|scheme|large[\s-]?cap|mid[\s-]?cap|small[\s-]?cap|flexi[\s-]?cap|elss|{ALTERNATION})"

_COMPARISON = _rules(
    r"\bwhich\b[^?]*\b(?:better|best|safer|safest|higher|lower|top)\b",
    r"\b(?:better|safer) than\b",
    r"\bvs\.?\b|\bversus\b",
    rf"\bcompare\b[^?]*\b{_FUND}",
    r"\bcomparison (?:of|between)\b",
    r"\b(?:best|top)\b[^?]*\b(?:fund|scheme)s?\b",
    r"\boutperform",
)
_RETURNS = _rules(
    r"\bwhat will\b[^?]*\b(?:become|be worth|grow)\b",
    r"\bhow much (?:will|would|can|could)\b[^?]*\b(?:get|make|earn|become|grow|have)\b",
    r"\b(?:expected|past|annual|historical|cagr|xirr)\b[^?]*\breturns?\b",
    r"\breturns? (?:of|on|from|did|does|will|has|have|in)\b",
    r"\b(?:what|how)\b[^?]*\breturns?\b",
    r"\b(?:cagr|xirr)\b",
    r"\b(?:calculate|calculator|project(?:ion)?|maturity value|future value)\b",
    r"\bin \d+ years?\b[^?]*\b(?:become|worth|get)\b",
)
_ADVICE = _rules(
    r"\b(?:should|shall|can) i (?:invest|buy|sell|redeem|switch|stop|continue|start|put|choose|pick)\b",
    r"\bshould i\b[^?]*\b(?:fund|scheme|sip)\b",
    r"\b(?:good|right|safe|suitable|worth)\b[^?]*\b(?:for me|to invest|investment|to buy)\b",
    r"\b(?:recommend|suggest|advise)\b",
    r"\b(?:portfolio|allocat\w+)\b",
    r"\bwhere (?:should|do) i (?:invest|put)\b",
    r"\bis (?:it|this)\b[^?]*\bgood\b",
    r"\bworth (?:investing|buying)\b",
    r"\bwhat do you think\b",
)


# "Returns" that are documents or index names, not performance.
_NOT_PERFORMANCE = re.compile(r"\b(?:income[\s-]?tax|tax|total) returns?\b", re.I)


def check_request(text: SafeText) -> ScopeVerdict:
    text = _NOT_PERFORMANCE.sub(" ", text)
    for verdict, rules in (
        (ScopeVerdict.COMPARISON, _COMPARISON),
        (ScopeVerdict.RETURNS, _RETURNS),
        (ScopeVerdict.ADVICE, _ADVICE),
    ):
        if rules.search(text):
            return verdict
    return ScopeVerdict.ALLOW
