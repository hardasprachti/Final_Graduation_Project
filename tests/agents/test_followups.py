"""Three follow-ups found by asking real questions: reviewer context, unsupported funds, partial answers."""

import datetime as dt

import pytest

from backend.agents.draft import FLAG_PARTIAL, REST_NOT_COVERED, Draft, assemble
from backend.agents.orchestrator import classify
from backend.agents.pipeline import handle_question
from backend.agents.rag import Assessment, Claim, Composition, Plan, RagResult, answer
from backend.agents.reviewer import Verdict, review
from backend.db import models
from backend.llm.fake import FakeLLM
from backend.safety.pii import scrub
from backend.safety.validators import count_sentences
from backend.sources.index import Chunk
from backend.types import Classification
from tests.conftest import FIXTURES

MID = "https://amc.example.org/hdfc-mid-cap"


@pytest.fixture(autouse=True)
def _sources(test_sources):
    pass


def classified(intent="factual_fund", scheme="hdfc_mid_cap", fact="exit_load", confidence=0.9):
    return Classification(intent=intent, scheme_id=scheme, fact_type=fact, confidence=confidence)


def mid_chunk(corpus, needle="1% if units"):
    return next(c for c in corpus.search(scrub(needle).text, "hdfc_mid_cap", k=20) if needle in c.text)


# --- 1. the reviewer sees which page a passage comes from -------------------------------------


def test_the_reviewer_is_shown_the_page_title_of_each_passage(corpus):
    chunk = mid_chunk(corpus)
    claim = Claim(text="Exit load is 1% if units are redeemed within 1 year.", chunk_id=chunk.id)
    draft = Draft("answer", claim.text, MID, dt.date.today(), {}, [], [claim])
    llm = FakeLLM({"review": Verdict(verdict="pass", reasons=[])})
    review(draft, [claim], corpus, llm)
    assert "HDFC Mid Cap Fund" in llm.calls[0]["prompt"]


# --- 2. a fund we do not carry is "not covered", not "which fund?" ----------------------------


def model_says(scheme=None, intent="factual_fund"):
    return FakeLLM({"classify": classified(intent=intent, scheme=scheme)})


@pytest.mark.parametrize("text", [
    "What is the expense ratio of HDFC Flexi Cap Fund?",
    "exit load on HDFC ELSS tax saver",
    "What is the expense ratio of Motilal Oswal Midcap Fund?",
    "expense ratio of SBI small cap fund",
])
def test_a_fund_we_do_not_carry_is_out_of_scope(text):
    assert classify(scrub(text), model_says()).intent == "out_of_scope"


@pytest.mark.parametrize("text", [
    "What is the exit load?",
    "HDFC exit load?",
    "I pay from my SBI account, what is the exit load?",
])
def test_a_question_that_names_no_unsupported_fund_still_asks_which_fund(text):
    assert classify(scrub(text), model_says()).intent == "factual_fund"


def test_with_two_houses_a_question_naming_neither_asks_which_fund(monkeypatch):
    from backend.settings import get_settings

    monkeypatch.setattr(get_settings(), "sources_config", FIXTURES / "sources_two_houses.yaml")
    assert classify(scrub("midcap exit load?"), model_says()).intent == "factual_fund"
    assert classify(scrub("SBI mid cap exit load?"), model_says()).intent == "out_of_scope"


def test_an_unsupported_fund_gets_the_not_covered_reply(corpus, db):
    llm = model_says()
    question_id = handle_question("What is the expense ratio of HDFC Flexi Cap Fund?", llm, corpus)
    draft = db.query(models.Draft).filter_by(question_id=question_id).one()
    assert draft.kind == "not_covered" and draft.body.startswith("I couldn't find this")
    assert "Please tell me which fund" not in draft.body and [c["task"] for c in llm.calls] == ["classify"]


# --- 3. a partial answer says what it knows and what it does not ------------------------------


class FakeIndex:
    def __init__(self, chunks):
        self.chunks = chunks

    def search(self, query, scheme_id, k=12):
        return self.chunks


def kyc_chunk():
    text = scrub("Clients must update their KYC records when details change.").text
    url, checked = "https://amfi.example.org/kyc", dt.date(2026, 12, 13)
    return Chunk(7, url, "AMFI KYC guide", None, "Update", text, checked)


def partial_model(partial):
    return FakeLLM({
        "plan": Plan(queries=["update kyc"]),
        "assess": Assessment(sufficient=False, partial=partial, missing="the steps"),
        "compose": Composition(claims=[Claim(text="Clients must update KYC records.", chunk_id=7)]),
    })


def run(db, llm):
    c = classified(scheme=None, fact="kyc_steps", intent="process_kyc")
    return answer(scrub("How do I update my KYC?").text, c, llm, FakeIndex([kyc_chunk()]), db)


def test_passages_that_answer_part_of_the_question_give_a_partial_answer(db):
    result = run(db, partial_model(True))
    assert result.covered and result.partial and result.rounds == 3
    assert [claim.chunk_id for claim in result.claims] == [7]


def test_unrelated_passages_are_still_not_covered(db):
    result = run(db, partial_model(False))
    assert not result.covered and not result.partial and result.claims == []


def test_a_partial_draft_says_what_is_missing_and_stays_within_three_sentences(corpus):
    chunk = mid_chunk(corpus)
    claims = [Claim(text=f"Fact {n} about the exit load.", chunk_id=chunk.id) for n in range(3)]
    rag = RagResult(True, claims, ["HDFC Mid Cap Fund"], "search", 3, partial=True)
    draft = assemble(scrub("How do I get my exit load refunded?"), classified(), rag, corpus)
    assert draft.kind == "answer" and draft.body.endswith(REST_NOT_COVERED)
    assert count_sentences(draft.body) <= 3 and FLAG_PARTIAL in draft.flags
    assert draft.routing_note["partial"] is True
