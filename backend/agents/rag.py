"""Agentic RAG: plan, retrieve, assess, and only then compose. No web and no write access."""

from dataclasses import dataclass

from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.link.canonical import CanonicalMatch, find_explainer
from backend.llm import prompts
from backend.llm.client import LLMClient
from backend.safety.pii import SafeText, join, scrub, tagged
from backend.settings import get_limits
from backend.sources.index import Chunk, Index
from backend.types import SCHEME_FACT_TYPES, Classification

MAX_PASSAGES = 24


class Plan(BaseModel):
    queries: list[str]


class Assessment(BaseModel):
    sufficient: bool
    missing: str
    # The passages answer part of the question (e.g. say a step is required, not how to do it).
    partial: bool = False


class Claim(BaseModel):
    text: str
    chunk_id: int


class Composition(BaseModel):
    claims: list[Claim]


@dataclass
class RagResult:
    covered: bool
    claims: list[Claim]
    searched: list[str]  # document titles
    answered_from: str  # "search" or "explainer:<id>"
    rounds: int
    partial: bool = False  # only part of the question is answered; the reply says so


def passage(chunk_id: int, body: SafeText) -> SafeText:
    return tagged("passage", body, chunk_id=chunk_id)


def chunk_passage(chunk: Chunk) -> SafeText:
    heading = scrub(f"{chunk.title} - {chunk.section}").text
    return passage(chunk.id, join([heading, chunk.text]))


def _sufficient(llm: LLMClient, question: SafeText, passages: list[SafeText]) -> Assessment:
    return llm.complete(
        task="assess",
        system=prompts.ASSESS,
        prompt=join([question, *passages]),
        schema=Assessment,
        effort="medium",
    )


def _compose(llm, question, passages, allowed: set[int], feedback: tuple[str, ...]) -> list[Claim]:
    notes = [tagged("feedback", scrub(note).text) for note in feedback]
    result = llm.complete(
        task="compose",
        system=prompts.COMPOSE,
        prompt=join([question, *passages, *notes]),
        schema=Composition,
        effort="medium",
    )
    return [claim for claim in result.claims if claim.chunk_id in allowed]


def _from_explainer(llm, question, match: CanonicalMatch, feedback) -> list[Claim]:
    passages = [passage(b.chunk_id, scrub(b.text).text) for b in match.bullets]
    if not passages or not _sufficient(llm, question, passages).sufficient:
        return []
    return _compose(llm, question, passages, {b.chunk_id for b in match.bullets}, feedback)


def answer(
    q: SafeText,
    c: Classification,
    llm: LLMClient,
    index: Index,
    session: Session,
    feedback: tuple[str, ...] = (),
) -> RagResult:
    if c.scheme_id is None and c.fact_type in SCHEME_FACT_TYPES:
        return RagResult(False, [], [], "search", 0)
    question = tagged("question", q)

    match = find_explainer(session, q, c.scheme_id, c.fact_type)
    if match:
        claims = _from_explainer(llm, question, match, feedback)
        if claims:
            return RagResult(True, claims, [], f"explainer:{match.explainer_id}", 0)

    found: dict[int, Chunk] = {}
    searched: list[str] = []
    missing = ""
    last = None  # the final round's assessment and passages, for a partial answer
    rounds = get_limits().rag_max_rounds
    for round_number in range(1, rounds + 1):
        hint = [tagged("missing", scrub(missing).text)] if missing else []
        plan = llm.complete(
            task="plan", system=prompts.PLAN, prompt=join([question, *hint]), schema=Plan, effort="medium"
        )
        for query in plan.queries[:3] or [str(q)]:
            for chunk in index.search(scrub(query).text, c.scheme_id):
                found.setdefault(chunk.id, chunk)
                if chunk.title not in searched:
                    searched.append(chunk.title)
        if not found:
            missing = "no passages were found"
            continue
        newest = list(found.values())[-MAX_PASSAGES:]
        passages = [chunk_passage(chunk) for chunk in newest]
        assessment = _sufficient(llm, question, passages)
        if assessment.sufficient:
            claims = _compose(llm, question, passages, {chunk.id for chunk in newest}, feedback)
            return RagResult(bool(claims), claims, searched, "search", round_number)
        missing = assessment.missing
        last = (assessment, newest, passages)
    if last and last[0].partial:
        claims = _compose(llm, question, last[2], {chunk.id for chunk in last[1]}, feedback)
        if claims:
            return RagResult(True, claims, searched, "search", rounds, partial=True)
    return RagResult(False, [], searched, "search", rounds)
