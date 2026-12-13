import datetime as dt

from backend.db import models
from backend.link import canonical, repeat
from backend.link.canonical import Bullet
from backend.safety.pii import scrub
from backend.types import Classification

NOW = dt.datetime(2026, 12, 13, 12, tzinfo=dt.UTC)
MID = "https://amc.example.org/hdfc-mid-cap"


def q(text):
    return scrub(text).text


def classified(fact="exit_load", scheme="hdfc_mid_cap", intent="factual_fund"):
    return Classification(intent=intent, scheme_id=scheme, fact_type=fact, confidence=0.9)


def ask(db, text="exit load on mid cap?", at=NOW, **kwargs):
    question = models.Question(safe_text=q(text))
    db.add(question)
    db.flush()
    return repeat.record(db, question.id, classified(**kwargs), q(text), at)


def test_five_questions_in_a_week_are_repeated(db):
    for day in range(4):
        assert ask(db, at=NOW - dt.timedelta(days=day)) == "hdfc_mid_cap:exit_load"
    assert repeat.repeated(db, NOW) == []
    ask(db, "what is the mid cap exit load", at=NOW)
    [group] = repeat.repeated(db, NOW)
    assert (group.group_key, group.scheme_id, group.fact_type, group.count) == (
        "hdfc_mid_cap:exit_load", "hdfc_mid_cap", "exit_load", 5,
    )
    assert "exit load" in group.sample


def test_old_questions_are_not_counted(db):
    for _ in range(4):
        ask(db)
    ask(db, at=NOW - dt.timedelta(days=8))
    assert repeat.repeated(db, NOW) == []


def test_other_questions_group_by_meaning(db):
    first = ask(db, "How can I change the bank mandate in the Groww app?", fact="other", scheme=None)
    same = ask(db, "How do I change my bank mandate in the Groww app?", fact="other", scheme=None)
    different = ask(db, "Why does the app crash on the login screen?", fact="other", scheme=None)
    assert first == same != different


def explainer(db, fact="exit_load", scheme="hdfc_mid_cap", topic="exit load confusion", url=MID):
    return canonical.create(
        db, run_id=None, version=1, fact_type=fact, scheme_id=scheme, topic=q(topic),
        bullets=[Bullet("Exit load is 1% within 1 year.", url, 1)],
    ).id


def find(db, text="exit load?", scheme="hdfc_mid_cap", fact="exit_load"):
    return canonical.find_explainer(db, q(text), scheme, fact)


def test_only_an_approved_explainer_is_returned_for_its_scheme_and_fact(db):
    identifier = explainer(db)
    assert find(db) is None
    canonical.approve(db, identifier)
    match = find(db)
    assert match.explainer_id == identifier
    assert match.bullets == [Bullet("Exit load is 1% within 1 year.", MID, 1)]
    assert find(db, scheme="hdfc_small_cap") is None
    assert find(db, scheme=None) is None
    assert find(db, fact="expense_ratio") is None


def test_an_all_scheme_explainer_matches_any_scheme(db):
    canonical.approve(db, explainer(db, scheme=None))
    assert find(db, scheme="hdfc_small_cap") and find(db, scheme=None)


def test_newer_explainer_on_the_same_topic_retires_the_older(db):
    old, new = explainer(db), explainer(db)
    canonical.approve(db, old)
    canonical.approve(db, new)
    assert find(db).explainer_id == new
    assert db.get(models.Explainer, old).status == "retired"


def test_withdrawn_and_stale_explainers_are_hidden(db):
    identifier = explainer(db)
    canonical.approve(db, identifier)
    assert canonical.mark_stale(db, ["https://amc.example.org/other"]) == []
    assert canonical.mark_stale(db, [MID]) == [identifier]
    assert find(db) is None and db.get(models.Explainer, identifier).status == "stale"
    other = explainer(db)
    canonical.approve(db, other)
    canonical.withdraw(db, other)
    assert find(db) is None


def test_other_explainers_need_a_similar_question(db):
    identifier = explainer(db, fact="other", scheme=None, topic="How to change the bank mandate")
    canonical.approve(db, identifier)
    assert find(db, "How do I change my bank mandate?", scheme=None, fact="other")
    assert find(db, "Why does the app crash on login?", scheme=None, fact="other") is None
