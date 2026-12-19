"""Code, not the model, assembles a reply: one source, one link, one footer."""

import datetime as dt
from dataclasses import dataclass, field

from backend.agents.rag import Claim, RagResult
from backend.safety.pii import ScrubResult
from backend.settings import get_limits
from backend.sources.allowlist import educational_url, load_allowlist
from backend.sources.index import Index
from backend.types import SCHEME_FACT_TYPES, Classification, Intent

REFUSAL = (
    "I can share facts from official documents, but I can't give investment advice, compare funds or "
    "calculate returns. The link below explains how to evaluate mutual funds."
)
PERSONAL_DATA = (
    "I can't look up or act on personal details shared here. Please don't send PAN, Aadhaar, account "
    "numbers, OTPs or phone numbers; the link below has general investor guidance."
)
NOT_COVERED = (
    "I couldn't find this in our official sources. I searched: {titles}. "
    "Please check the official page below."
)
NO_FUND = "Please tell me which fund you mean, including its fund house, as details differ between funds."
REST_NOT_COVERED = "The rest of your question is not covered here."

FLAG_ADVICE = "Flagged: User asked for advice"
FLAG_PII = "Flagged: PII redacted"
FLAG_LOW_CONFIDENCE = "Flagged: Low confidence"
FLAG_REVIEWER = "Flagged: Reviewer concern"
FLAG_PARTIAL = "Flagged: Partial answer"

REFUSED = frozenset({Intent.advice, Intent.comparison, Intent.returns})


@dataclass
class Draft:
    kind: str  # "answer" | "refusal" | "not_covered"
    body: str
    citation_url: str
    footer_date: dt.date
    routing_note: dict
    flags: list[str]
    claims: list[Claim] = field(default_factory=list)


def render(d: Draft) -> str:
    return f"{d.body}\n{d.citation_url}\nLast updated from sources: {d.footer_date.isoformat()}"


def _flags(q: ScrubResult, c: Classification) -> list[str]:
    flags = []
    if c.intent in REFUSED:
        flags.append(FLAG_ADVICE)
    if q.findings:
        flags.append(FLAG_PII)
    if c.confidence < get_limits().low_confidence_below:
        flags.append(FLAG_LOW_CONFIDENCE)
    return flags


def _routing_note(c: Classification, rag: RagResult | None) -> dict:
    return {
        "intent": str(c.intent),
        "scheme_id": c.scheme_id,
        "fact_type": str(c.fact_type),
        "confidence": c.confidence,
        "answered_from": rag.answered_from if rag else "template",
        "rounds": rag.rounds if rag else 0,
        "searched": rag.searched if rag else [],
        "partial": bool(rag and rag.partial),
    }


def _scheme_page(scheme_id: str | None) -> str:
    for source in load_allowlist():
        if scheme_id and source.scheme_id == scheme_id:
            return source.url
    return educational_url()


def _template(kind: str, body: str, url: str, index: Index, note: dict, flags: list[str]) -> Draft:
    checked = index.source_date(url)
    if checked is None:
        raise LookupError("the linked source has never been fetched; refresh the sources first")
    return Draft(kind, body, url, checked, note, flags)


def not_covered(c: Classification, rag: RagResult | None, index: Index, flags: list[str]) -> Draft:
    titles = ", ".join((rag.searched if rag else [])[:4]) or "no matching documents"
    body = NOT_COVERED.format(titles=titles)
    return _template("not_covered", body, _scheme_page(c.scheme_id), index, _routing_note(c, rag), flags)


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def assemble(q: ScrubResult, c: Classification, rag: RagResult | None, index: Index) -> Draft:
    flags, note = _flags(q, c), _routing_note(c, rag)
    if c.intent in REFUSED:
        return _template("refusal", REFUSAL, educational_url(), index, note, flags)
    if c.intent == Intent.personal_data:
        return _template("refusal", PERSONAL_DATA, educational_url(), index, note, flags)
    if c.intent != Intent.out_of_scope:
        if c.scheme_id is None and c.fact_type in SCHEME_FACT_TYPES:
            return _template("not_covered", NO_FUND, educational_url(), index, note, flags)
    resolved = []
    if rag and rag.covered:
        resolved = [(claim, chunk) for claim in rag.claims if (chunk := index.get(claim.chunk_id))]
    if not resolved:
        return not_covered(c, rag, index, flags)

    # One reply cites one source: keep the first claim's page and say what was left out.
    source = resolved[0][1]
    kept = [claim for claim, chunk in resolved if chunk.source_url == source.source_url]
    sentences = [_sentence(claim.text) for claim in kept]
    partial = bool(rag and rag.partial)
    if partial:
        flags = [*flags, FLAG_PARTIAL]
    if len(kept) < len(resolved) or partial:
        kept = kept[: get_limits().reply_max_sentences - 1]
        sentences = sentences[: len(kept)] + [REST_NOT_COVERED]
    return Draft(
        "answer", " ".join(sentences), source.source_url, source.last_checked_at, note, flags, kept
    )
