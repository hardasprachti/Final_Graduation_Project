"""Two layers: checks in code, then the model. The reviewer passes, flags or blocks; it never rewrites."""

import re
from typing import Literal

from pydantic import BaseModel

from backend.agents.draft import Draft
from backend.agents.rag import Claim, passage
from backend.llm import prompts
from backend.llm.client import LLMClient
from backend.safety.pii import join, scrub, tagged
from backend.safety.validators import count_sentences, find_banned_phrases
from backend.settings import get_limits
from backend.sources.allowlist import is_allowed
from backend.sources.index import Index

_NUMBER = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")


class Verdict(BaseModel):
    verdict: Literal["pass", "flag", "block"]
    reasons: list[str]


def numbers(text: str) -> set[float]:
    return {float(n.replace(",", "")) for n in _NUMBER.findall(text)}


def ungrounded_numbers(claim_text: str, chunk) -> list[str]:
    allowed = numbers(f"{chunk.title} {chunk.section} {chunk.text}")
    return [f"{value:g}" for value in sorted(numbers(claim_text) - allowed)]


def _code_checks(d: Draft, claims: list[Claim], index: Index) -> list[str]:
    reasons = []
    if count_sentences(d.body) > get_limits().reply_max_sentences:
        reasons.append(f"more than {get_limits().reply_max_sentences} sentences")
    if "http" in d.body or "www." in d.body:
        reasons.append("the reply body must not contain links")
    if not is_allowed(d.citation_url):
        reasons.append("the citation is not on the allowlist")
    reasons += [f"banned phrase: {phrase}" for phrase in find_banned_phrases(d.body)]
    if scrub(d.body).findings:
        reasons.append("the reply contains personal data")
    if not claims:
        reasons.append("no claims support this reply")
    for claim in claims:
        chunk = index.get(claim.chunk_id)
        if chunk is None or chunk.source_url != d.citation_url:
            reasons.append("a claim is not supported by the cited source")
        elif missing := ungrounded_numbers(claim.text, chunk):
            reasons.append(f"numbers not in the cited passage: {', '.join(missing)}")
    return reasons


def review(d: Draft, claims: list[Claim], index: Index, llm: LLMClient) -> Verdict:
    if d.kind != "answer":
        return Verdict(verdict="pass", reasons=[])  # fixed copy written by code
    reasons = _code_checks(d, claims, index)
    if reasons:
        return Verdict(verdict="block", reasons=reasons)
    evidence = []
    for claim in claims:
        chunk = index.get(claim.chunk_id)
        evidence.append(tagged("claim", scrub(claim.text).text, chunk_id=claim.chunk_id))
        evidence.append(passage(claim.chunk_id, chunk.text))
    return llm.complete(
        task="review",
        system=prompts.REVIEW,
        prompt=join([tagged("reply", scrub(d.body).text), *evidence]),
        schema=Verdict,
        effort="medium",
    )
