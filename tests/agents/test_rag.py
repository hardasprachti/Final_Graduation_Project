import datetime as dt

import pytest

from backend.agents.rag import Assessment, Claim, Composition, Plan, answer
from backend.link import canonical
from backend.link.canonical import Bullet
from backend.llm.fake import FakeLLM
from backend.safety.pii import scrub
from backend.sources.index import Chunk
from backend.types import Classification

MID = "https://amc.example.org/hdfc-mid-cap"


@pytest.fixture(autouse=True)
def _sources(test_sources):
    pass


def chunk(identifier, scheme="hdfc_mid_cap", title="HDFC Mid Cap Fund", text="Exit load is 1%."):
    return Chunk(identifier, MID, title, scheme, "Exit load", scrub(text).text, dt.date(2026, 12, 13))


class FakeIndex:
    def __init__(self, chunks):
        self.chunks, self.calls = chunks, []

    def search(self, query, scheme_id, k=8):
        self.calls.append((query, scheme_id))
        return [c for c in self.chunks if c.scheme_id in (scheme_id, None)]


def model(assess, claims=(Claim(text="Exit load is 1%.", chunk_id=1),)):
    return FakeLLM({
        "plan": Plan(queries=["exit load"]),
        "assess": [Assessment(sufficient=ok, missing="" if ok else "the figure") for ok in assess],
        "compose": Composition(claims=list(claims)),
    })


def classified(scheme="hdfc_mid_cap", fact="exit_load"):
    return Classification(intent="factual_fund", scheme_id=scheme, fact_type=fact, confidence=0.9)


def run(db, llm, index, c=None, text="exit load on HDFC mid cap?", **kwargs):
    return answer(scrub(text).text, c or classified(), llm, index, db, **kwargs)


def test_answers_from_retrieved_passages(db):
    llm, index = model([True]), FakeIndex([chunk(1)])
    result = run(db, llm, index)
    assert result.covered and result.rounds == 1 and result.answered_from == "search"
    assert result.claims == [Claim(text="Exit load is 1%.", chunk_id=1)]
    assert result.searched == ["HDFC Mid Cap Fund"]
    assert index.calls == [("exit load", "hdfc_mid_cap")]
    assert {call["effort"] for call in llm.calls} == {"medium"}


def test_approved_explainer_is_used_without_searching(db):
    identifier = canonical.create(
        db, run_id=None, version=1, fact_type="exit_load", scheme_id="hdfc_mid_cap",
        topic=scrub("exit load").text, bullets=[Bullet("Exit load is 1%.", MID, 1)],
    ).id
    canonical.approve(db, identifier)
    index = FakeIndex([])
    result = run(db, model([True]), index)
    assert result.answered_from == f"explainer:{identifier}" and result.covered
    assert index.calls == []


def test_explainer_that_does_not_answer_falls_back_to_search(db):
    identifier = canonical.create(
        db, run_id=None, version=1, fact_type="exit_load", scheme_id="hdfc_mid_cap",
        topic=scrub("exit load").text, bullets=[Bullet("Exit load is a fee.", MID, 9)],
    ).id
    canonical.approve(db, identifier)
    index = FakeIndex([chunk(1)])
    result = run(db, model([False, True]), index)
    assert result.answered_from == "search" and index.calls


def test_sufficient_on_the_second_round(db):
    llm = model([False, True])
    result = run(db, llm, FakeIndex([chunk(1)]))
    assert result.covered and result.rounds == 2
    second_plan = [c for c in llm.calls if c["task"] == "plan"][1]
    assert "the figure" in second_plan["prompt"]


def test_never_sufficient_is_not_covered(db):
    result = run(db, model([False, False, False]), FakeIndex([chunk(1), chunk(2, None, "AMFI KYC guide")]))
    assert not result.covered and result.rounds == 3 and result.claims == []
    assert result.searched == ["HDFC Mid Cap Fund", "AMFI KYC guide"]


def test_claims_citing_unretrieved_chunks_are_discarded(db):
    claims = [Claim(text="Exit load is 1%.", chunk_id=1), Claim(text="Invented.", chunk_id=99)]
    result = run(db, model([True], claims), FakeIndex([chunk(1)]))
    assert [c.chunk_id for c in result.claims] == [1]


def test_only_unretrieved_claims_means_not_covered(db):
    result = run(db, model([True], [Claim(text="Invented.", chunk_id=99)]), FakeIndex([chunk(1)]))
    assert not result.covered


@pytest.mark.parametrize("text", ["expense ratio of HDFC Flexi Cap", "what is the expense ratio?"])
def test_no_named_fund_stops_before_retrieval(db, text):
    llm, index = FakeLLM(), FakeIndex([chunk(1)])
    result = run(db, llm, index, classified(scheme=None, fact="expense_ratio"), text)
    assert not result.covered and result.claims == [] and index.calls == [] and llm.calls == []


def test_feedback_reaches_the_composer(db):
    llm = model([True])
    run(db, llm, FakeIndex([chunk(1)]), feedback=("too many sentences",))
    compose = next(c for c in llm.calls if c["task"] == "compose")
    assert "too many sentences" in compose["prompt"]
