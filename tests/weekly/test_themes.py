import datetime as dt

import pytest

from backend.db.models import Review
from backend.llm.fake import FakeLLM
from backend.safety.pii import scrub
from backend.weekly.themes import (
    Assignment,
    Assignments,
    Confusion,
    ThemeList,
    ThemeSpec,
    assign,
    find_confusion,
    propose_themes,
    top_themes,
)


@pytest.fixture(autouse=True)
def _sources(test_sources):
    pass


def reviews(count):
    return [
        Review(id=i, rating=2, date=dt.date(2026, 12, 1), safe_text=scrub(f"review {i}").text, redacted=False)
        for i in range(1, count + 1)
    ]


def themes(*labels):
    return [ThemeSpec(label=label, description=label) for label in labels]


def test_at_most_five_themes():
    llm = FakeLLM({"propose_themes": ThemeList(themes=themes(*"abcdefg"))})
    assert [t.label for t in propose_themes(reviews(3), llm)] == list("abcde")
    assert llm.calls[0]["effort"] == "medium" and "onboarding" in llm.calls[0]["prompt"]


def test_theme_proposal_uses_a_bounded_sample():
    llm = FakeLLM({"propose_themes": ThemeList(themes=themes("a"))})
    propose_themes(reviews(450), llm)
    assert llm.calls[0]["prompt"].count("<review ") == 200


def test_no_reviews_means_no_model_call():
    llm = FakeLLM()
    assert propose_themes([], llm) == [] and find_confusion([], llm) is None
    assert assign([], themes("a"), llm) == {} and llm.calls == []


def test_every_review_gets_exactly_one_assignment():
    llm = FakeLLM({"assign": [
        Assignments(assignments=[
            Assignment(review_id=1, label="KYC"), Assignment(review_id=1, label="Payments"),
            Assignment(review_id=99, label="KYC"),
        ]),
        Assignments(assignments=[Assignment(review_id=3, label="nonsense")]),
    ]})
    result = assign(reviews(3), themes("KYC", "Payments"), llm, batch_size=2)
    assert result == {1: "KYC", 2: "unclassified", 3: "unclassified"}
    assert len(llm.calls) == 2 and llm.calls[0]["effort"] == "low"


def test_top_themes():
    labels = ["b", "a", "unclassified", "unclassified", "c", "d", "d", "unclassified"]
    assignments = dict(enumerate(labels, start=1))
    assert top_themes(assignments) == [("d", 2), ("a", 1), ("b", 1)]


def confusion(ids, scheme="hdfc_mid_cap"):
    return Confusion(summary="exit load", fact_type="exit_load", scheme_id=scheme, review_ids=ids)


def test_confusion_keeps_only_real_review_ids():
    llm = FakeLLM({"confusion": confusion([2, 99, 2], scheme="made_up")})
    result = find_confusion(reviews(3), llm)
    assert result.review_ids == [2] and result.scheme_id is None


def test_confusion_without_evidence_is_dropped():
    assert find_confusion(reviews(3), FakeLLM({"confusion": confusion([99])})) is None
