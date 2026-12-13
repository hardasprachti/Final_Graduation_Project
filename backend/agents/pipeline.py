"""The response loop: scrub -> save -> classify -> record -> retrieve -> assemble -> review -> save."""

import datetime as dt
import logging

from backend.agents.draft import (
    FLAG_REVIEWER,
    Draft,
    assemble,
    not_covered,
)
from backend.agents.orchestrator import classify
from backend.agents.rag import RagResult, answer
from backend.agents.reviewer import review
from backend.db import models
from backend.db.repo import audit
from backend.db.session import session_scope
from backend.link import repeat
from backend.llm.client import LLMClient
from backend.safety.pii import ScrubResult, scrub
from backend.settings import get_limits
from backend.sources.index import Index
from backend.types import Classification, Intent

log = logging.getLogger(__name__)
ANSWERABLE = frozenset({Intent.factual_fund, Intent.process_kyc})


def create_question(raw: str) -> tuple[int, ScrubResult]:
    """Scrub first; only the scrubbed text is ever stored."""
    result = scrub(raw)
    with session_scope() as s:
        question = models.Question(safe_text=result.text, findings=result.findings)
        s.add(question)
        s.flush()
        return question.id, result


def _retrieve(q, c: Classification, llm, index, feedback: tuple[str, ...] = ()) -> RagResult | None:
    if c.intent == Intent.out_of_scope:  # nothing to reason about: just name what was looked at
        titles = list(dict.fromkeys(chunk.title for chunk in index.search(q.text, None)))
        return RagResult(False, [], titles, "search", 1)
    if c.intent not in ANSWERABLE:
        return None
    with session_scope() as s:
        return answer(q.text, c, llm, index, s, feedback)


def _compose(q, c: Classification, llm: LLMClient, index: Index) -> Draft:
    rag = _retrieve(q, c, llm, index)
    draft = assemble(q, c, rag, index)
    verdict = review(draft, draft.claims, index, llm)
    for _ in range(get_limits().reviewer_max_revisions):
        if verdict.verdict != "block":
            break
        rag = _retrieve(q, c, llm, index, tuple(verdict.reasons))
        draft = assemble(q, c, rag, index)
        verdict = review(draft, draft.claims, index, llm)
    if verdict.verdict == "block":
        draft = not_covered(c, rag, index, draft.flags)
    if verdict.verdict != "pass":
        draft.flags = [*draft.flags, FLAG_REVIEWER]
        draft.routing_note["reviewer"] = [str(scrub(reason).text) for reason in verdict.reasons]
    return draft


def _save(question_id: int, draft: Draft, index: Index) -> None:
    with session_scope() as s:
        row = models.Draft(
            question_id=question_id,
            kind=draft.kind,
            body=scrub(draft.body).text,
            citation_url=draft.citation_url,
            footer_date=draft.footer_date,
            routing_note=draft.routing_note,
            flags=draft.flags,
        )
        s.add(row)
        s.flush()
        for claim in draft.claims:
            chunk = index.get(claim.chunk_id)
            s.add(
                models.Claim(
                    artifact_type="draft",
                    artifact_id=row.id,
                    text=scrub(claim.text).text,
                    chunk_id=claim.chunk_id,
                    source_url=chunk.source_url,
                )
            )
        source = draft.routing_note.get("answered_from", "")
        if draft.kind == "answer" and source.startswith("explainer:"):
            explainer = s.get(models.Explainer, int(source.split(":")[1]))
            explainer.reuse_count += 1
        audit(s, "system", f"drafts:{row.id}", None, {"body": draft.body, "status": "pending"})
        s.get_one(models.Question, question_id).status = "ready"


def process_question(question_id: int, llm: LLMClient, index: Index) -> None:
    try:
        with session_scope() as s:
            question = s.get_one(models.Question, question_id)
            q = ScrubResult(question.safe_text, question.findings)
        c = classify(q, llm)
        with session_scope() as s:
            question = s.get_one(models.Question, question_id)
            question.intent, question.scheme_id = c.intent, c.scheme_id
            question.fact_type, question.confidence = c.fact_type, c.confidence
            if c.intent in ANSWERABLE:
                repeat.record(s, question_id, c, q.text, dt.datetime.now(dt.UTC))
        _save(question_id, _compose(q, c, llm, index), index)
    except Exception as error:  # never an unchecked draft: fail the question instead
        log.warning("question %s failed: %s", question_id, type(error).__name__)
        with session_scope() as s:
            question = s.get_one(models.Question, question_id)
            question.status, question.error = "failed", scrub(f"{type(error).__name__}: {error}"[:300]).text


def handle_question(raw: str, llm: LLMClient, index: Index) -> int:
    question_id, _ = create_question(raw)
    process_question(question_id, llm, index)
    return question_id
