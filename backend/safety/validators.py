"""Checks applied to anything the system writes."""

import re

from backend.safety.fund_houses import ALTERNATION

_BANNED = [
    r"\byou (?:should|must|ought to|may want to|could consider) "
    r"(?:\w+ )?(?:invest|buy|sell|redeem|switch|hold|allocate)\w*",
    r"\b(?:we|i) (?:recommend|suggest|advise)\b",
    r"\b(?:recommended|advisable|suitable) (?:for you|to (?:invest|buy))\b",
    r"\b(?:good|great|excellent|smart|safe|best|ideal) (?:investment|choice|option|fund|pick)\b",
    r"\bconsider (?:investing|buying|switching|redeeming)\b",
    r"\bout[- ]?perform\w*",
    r"\bunder[- ]?perform\w*",
    r"\bguaranteed?\b",
    r"\b(?:better|worse|safer) than\b",
    r"\b(?:higher|lower|better|superior) returns?\b",
    r"\breturns? of \d",
    r"\bbeat(?:s|en)? the (?:market|benchmark|index)\b",
    rf"\brecommend\w* (?:{ALTERNATION}|this|the)\b",
]
_BANNED_RE = [re.compile(p, re.I) for p in _BANNED]

_ABBREVIATIONS = re.compile(
    r"\b(?:e\.g|i\.e|rs|no|co|ltd|pvt|mr|mrs|ms|dr|vs|etc|approx|inc|viz|st)\.(?=\s|$|,)", re.I
)


def find_banned_phrases(text: str) -> list[str]:
    return [m.group() for pattern in _BANNED_RE if (m := pattern.search(text))]


def count_sentences(text: str) -> int:
    cleaned = _ABBREVIATIONS.sub(lambda m: m.group()[:-1], text)
    return len([s for s in re.split(r"(?<=[.!?])[\"')\]]*\s+", cleaned.strip()) if re.search(r"\w", s)])


def count_words(text: str) -> int:
    return len([w for w in text.split() if re.search(r"\w", w)])
