"""The one-page pulse. Layout, counts and quotes come from code; the model only writes action ideas."""

import re
from dataclasses import dataclass

from pydantic import BaseModel

from backend.db.models import Review
from backend.link.repeat import RepeatedQuestion
from backend.llm import prompts
from backend.llm.client import LLMClient
from backend.safety.pii import SafeText, join, scrub, tagged
from backend.safety.validators import count_words, find_banned_phrases
from backend.settings import get_limits
from backend.sources.allowlist import scheme_names
from backend.weekly.themes import Confusion

OVER_LENGTH = "Over the word limit"
BANNED_WORDING = "Contains advice or comparison wording"
BLOCKING_FLAGS = frozenset({OVER_LENGTH, BANNED_WORDING})
FEW_QUOTES = "Fewer quotes than usual"
FEW_IDEAS = "Fewer action ideas than usual"

MAX_REPEATED = 5
MAX_IDEA_WORDS = 20
MAX_CONFUSION_WORDS = 25
MAX_CANDIDATES = 60
_COUNT_CLAIM = re.compile(
    r"\d[\d,]*\s*(?:%|percent\b|reviews?\b|questions?\b|users?\b|times\b|people\b)", re.I
)


class PulseWriting(BaseModel):
    quote_review_ids: list[int]
    action_ideas: list[str]


@dataclass
class Pulse:
    content: str
    quote_review_ids: list[int]
    flags: list[str]


def _line(text: str) -> SafeText:
    return scrub(text).text


def _safe_prose(text: str) -> bool:
    return not find_banned_phrases(text) and not _COUNT_CLAIM.search(text)


def _quotable(review: Review) -> bool:
    text = review.safe_text
    return (
        not review.redacted
        and bool(text.strip())
        and count_words(text) <= get_limits().quote_max_words
        and not find_banned_phrases(text)
    )


def _fact(fact_type: str) -> str:
    return str(fact_type).replace("_", " ")


def _repeated_line(item: RepeatedQuestion) -> str:
    subject = scheme_names().get(item.scheme_id or "", "General")
    topic = _fact(item.fact_type)
    if item.fact_type == "other" and _safe_prose(item.sample):
        topic = " ".join(item.sample.split()[:8])
    return f"- {subject}, {topic}: asked {item.count} times"


def _confusion_line(confusion: Confusion | None) -> str:
    if confusion is None:
        return "None identified this week."
    summary = " ".join(confusion.summary.split()[:MAX_CONFUSION_WORDS])
    return summary if _safe_prose(summary) else f"Users are unsure about {_fact(confusion.fact_type)}."


def _layout(top, confusion, repeated, quotes: list[Review], ideas: list[str], reviews) -> SafeText:
    first, last = min(r.date for r in reviews), max(r.date for r in reviews)
    lines = [_line(f"Groww weekly pulse ({first.isoformat()} to {last.isoformat()})"), _line("")]
    lines.append(_line("Top themes"))
    for number, (label, count) in enumerate(top, start=1):
        lines.append(_line(f"{number}. {label if _safe_prose(label) else 'Theme'}: {count} reviews"))
    lines += [_line(""), _line("What users said")]
    # Quotes are the stored text itself, joined without re-processing, so they stay verbatim.
    lines += [join([_line('- "'), quote.safe_text, _line('"')], sep="") for quote in quotes]
    lines += [_line(""), _line("Repeated investor questions")]
    lines += [_line(_repeated_line(item)) for item in repeated[:MAX_REPEATED]] or [_line("- None this week")]
    if len(repeated) > MAX_REPEATED:
        lines.append(_line(f"- and {len(repeated) - MAX_REPEATED} more"))
    lines += [_line(""), _line("Main confusion"), _line(_confusion_line(confusion))]
    lines += [_line(""), _line("Action ideas")]
    lines += [_line(f"- {idea}") for idea in ideas]
    return join(lines)


def _prompt(top, confusion, repeated, candidates: list[Review]) -> SafeText:
    themes = "\n".join(f"{label}: {count} reviews" for label, count in top)
    parts = [tagged("themes", _line(themes))]
    parts.append(tagged("confusion", _line(_confusion_line(confusion))))
    parts.append(tagged("repeated", _line("\n".join(_repeated_line(item) for item in repeated))))
    parts += [tagged("review", r.safe_text, id=r.id) for r in candidates]
    return join(parts)


def _pick_quotes(chosen: list[int], confusion, candidates: list[Review]) -> list[Review]:
    """The model chooses; anything ineligible is replaced by code, preferring the confusion's evidence."""
    by_id = {r.id: r for r in candidates}
    preferred = [*chosen, *(confusion.review_ids if confusion else []), *by_id]
    return [by_id[i] for i in dict.fromkeys(preferred) if i in by_id][: get_limits().quotes]


def build_pulse(
    top: list[tuple[str, int]],
    confusion: Confusion | None,
    repeated: list[RepeatedQuestion],
    reviews: list[Review],
    llm: LLMClient,
) -> Pulse:
    limits = get_limits()
    if not reviews:
        content = join([_line("Groww weekly pulse"), _line("No reviews were available for this period.")])
        return Pulse(content, [], [FEW_QUOTES])
    candidates = [r for r in reviews if _quotable(r)]
    prompt = _prompt(top, confusion, repeated, candidates[-MAX_CANDIDATES:])
    for _ in range(1 + limits.weekly_max_retries):
        reply = llm.complete(
            task="pulse", system=prompts.PULSE, prompt=prompt, schema=PulseWriting, effort="medium"
        )
        quotes = _pick_quotes(reply.quote_review_ids, confusion, candidates)
        ideas = [
            " ".join(idea.split())
            for idea in reply.action_ideas
            if idea.strip() and _safe_prose(idea)
        ][: limits.action_ideas]
        content = _layout(top, confusion, repeated, quotes, ideas, reviews)
        too_long = count_words(content) > limits.pulse_max_words or any(
            count_words(idea) > MAX_IDEA_WORDS for idea in ideas
        )
        if not too_long and len(ideas) == limits.action_ideas:
            break
    flags = []
    if count_words(content) > limits.pulse_max_words:
        flags.append(OVER_LENGTH)
    if len(ideas) < limits.action_ideas:
        flags.append(FEW_IDEAS)
    if len(quotes) < limits.quotes:
        flags.append(FEW_QUOTES)
    return Pulse(content, [quote.id for quote in quotes], flags)
