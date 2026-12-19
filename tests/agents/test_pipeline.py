import datetime as dt

import pytest
from sqlalchemy import text

from backend.agents.draft import Draft, render
from backend.agents.pipeline import handle_question
from backend.agents.rag import Assessment, Claim, Composition, Plan
from backend.agents.reviewer import Verdict, review
from backend.db import models
from backend.db.models import Base
from backend.link import canonical
from backend.link.canonical import Bullet
from backend.llm.client import LLMError
from backend.llm.fake import FakeLLM
from backend.safety.pii import scrub
from backend.types import Classification

MID = "https://amc.example.org/hdfc-mid-cap"
KYC = "https://amfi.example.org/kyc"
EDUCATIONAL = "https://investor.sebi.gov.in/"


def classification(intent="factual_fund", scheme="hdfc_mid_cap", fact="exit_load", confidence=0.9):
    return Classification(intent=intent, scheme_id=scheme, fact_type=fact, confidence=confidence)


def chunk_id(corpus, url, needle, scheme="hdfc_mid_cap"):
    results = corpus.search(scrub(needle).text, scheme, k=20)
    return next(c.id for c in results if c.source_url == url and needle in c.text)


def model(*compositions, verdicts=None, **kwargs):
    return FakeLLM({
        "classify": classification(**kwargs),
        "plan": Plan(queries=["exit load"]),
        "assess": Assessment(sufficient=True, missing=""),
        "compose": [Composition(claims=list(c)) for c in compositions],
        "review": verdicts or Verdict(verdict="pass", reasons=[]),
    })


def latest_draft(db, question_id):
    db.expire_all()
    return db.query(models.Draft).filter_by(question_id=question_id).one()


def exit_claim(corpus, text_="Exit load is 1% if units are redeemed within 1 year."):
    return Claim(text=text_, chunk_id=chunk_id(corpus, MID, "1% if units"))


def test_render_has_one_link_then_the_footer():
    draft = Draft("answer", "Exit load is 1%.", MID, dt.date(2026, 12, 13), {}, [])
    assert render(draft).split("\n")[-2:] == [MID, "Last updated from sources: 2026-12-13"]
    assert render(draft).count("http") == 1


def test_answer_draft_is_saved_with_claims_and_audit(corpus, db):
    llm = model([exit_claim(corpus)])
    question_id = handle_question("What is the exit load on HDFC Mid-cap?", llm, corpus)
    draft = latest_draft(db, question_id)
    assert (draft.kind, draft.citation_url, draft.status) == ("answer", MID, "pending")
    assert draft.footer_date == dt.date.today() and draft.flags == []
    assert draft.routing_note["answered_from"] == "search" and draft.routing_note["intent"] == "factual_fund"
    [claim] = db.query(models.Claim).filter_by(artifact_type="draft", artifact_id=draft.id).all()
    assert claim.source_url == MID
    question = db.get(models.Question, question_id)
    assert question.status == "ready" and question.group_key == "hdfc_mid_cap:exit_load"
    assert db.query(models.AuditEvent).filter_by(entity=f"drafts:{draft.id}").count() == 1


def test_claims_from_a_second_source_are_dropped_and_reported(corpus, db):
    kyc = Claim(text="An exit load is a fee.", chunk_id=chunk_id(corpus, KYC, "fee charged"))
    llm = model([exit_claim(corpus), kyc])
    draft = latest_draft(db, handle_question("exit load on HDFC Mid-cap?", llm, corpus))
    assert draft.citation_url == MID and "is a fee" not in draft.body
    assert "rest of your question is not covered" in draft.body


@pytest.mark.parametrize("body,url,reason", [
    ("One. Two. Three. Four.", MID, "sentences"),
    ("Exit load is 7%.", MID, "7"),
    ("Exit load is 1%, and it is a great investment.", MID, "phrase"),
    ("Exit load is 1%.", "https://blog.example.com/x", "allowlist"),
])
def test_deterministic_checks_block_without_the_model(corpus, body, url, reason):
    identifier = chunk_id(corpus, MID, "1% if units")
    draft = Draft("answer", body, url, dt.date.today(), {}, [])
    llm = FakeLLM()
    verdict = review(draft, [Claim(text=body, chunk_id=identifier)], corpus, llm)
    assert verdict.verdict == "block" and llm.calls == []
    assert any(reason in r for r in verdict.reasons), verdict.reasons


def test_template_drafts_skip_the_checks(corpus):
    draft = Draft("refusal", "I can't compare funds.", EDUCATIONAL, dt.date.today(), {}, [])
    llm = FakeLLM()
    assert review(draft, [], corpus, llm).verdict == "pass" and llm.calls == []


def test_one_block_gives_one_revision_with_the_reasons(corpus, db):
    bad = exit_claim(corpus, "Exit load is 9%.")
    llm = model([bad], [exit_claim(corpus)])
    draft = latest_draft(db, handle_question("exit load on HDFC Mid-cap?", llm, corpus))
    composes = [c for c in llm.calls if c["task"] == "compose"]
    assert draft.kind == "answer" and len(composes) == 2
    assert "<feedback>" in composes[1]["prompt"] and "9" in composes[1]["prompt"]


def test_two_blocks_give_the_not_covered_draft(corpus, db):
    bad = exit_claim(corpus, "Exit load is 9%.")
    llm = model([bad], [bad])
    draft = latest_draft(db, handle_question("exit load on HDFC Mid-cap?", llm, corpus))
    assert draft.kind == "not_covered" and draft.citation_url == MID
    assert "I searched: " in draft.body and "HDFC Mid Cap Fund" in draft.body
    assert "Flagged: Reviewer concern" in draft.flags and "9%" not in draft.body
    assert db.query(models.Claim).filter_by(artifact_id=draft.id, artifact_type="draft").count() == 0


def test_reviewer_flag_is_shown(corpus, db):
    llm = model([exit_claim(corpus)], verdicts=Verdict(verdict="flag", reasons=["check wording"]))
    draft = latest_draft(db, handle_question("exit load on HDFC Mid-cap?", llm, corpus))
    assert "Flagged: Reviewer concern" in draft.flags
    assert draft.routing_note["reviewer"] == ["check wording"]


def test_advice_is_refused_with_the_educational_link(corpus, db):
    llm = FakeLLM({"classify": classification(intent="advice", fact="other")})
    draft = latest_draft(db, handle_question("Should I invest in HDFC Mid-cap?", llm, corpus))
    assert draft.kind == "refusal" and draft.citation_url == EDUCATIONAL
    assert "Flagged: User asked for advice" in draft.flags
    assert [c["task"] for c in llm.calls] == ["classify"]


def test_no_fund_named_asks_which_fund(corpus, db):
    llm = FakeLLM({"classify": classification(scheme=None, fact="expense_ratio", confidence=0.3)})
    draft = latest_draft(db, handle_question("what is the expense ratio?", llm, corpus))
    assert draft.body.startswith("Please tell me which fund you mean")
    assert "HDFC" not in draft.body
    assert draft.citation_url == EDUCATIONAL and "Flagged: Low confidence" in draft.flags
    assert "0.75" not in draft.body


def test_out_of_scope_says_what_was_searched(corpus, db):
    llm = FakeLLM({"classify": classification(intent="out_of_scope", scheme=None, fact="other")})
    draft = latest_draft(db, handle_question("who won the cricket match?", llm, corpus))
    assert draft.kind == "not_covered" and "I searched: " in draft.body


def test_model_failure_saves_no_draft(corpus, db):
    llm = FakeLLM({"classify": LLMError("down")})
    question_id = handle_question("exit load on HDFC Mid-cap?", llm, corpus)
    db.expire_all()
    assert db.get(models.Question, question_id).status == "failed"
    assert db.query(models.Draft).count() == 0


def test_explainer_reuse_is_counted(corpus, db):
    identifier = canonical.create(
        db, run_id=None, version=1, fact_type="exit_load", scheme_id="hdfc_mid_cap",
        topic=scrub("exit load").text,
        bullets=[Bullet("Exit load is 1% within 1 year.", MID, chunk_id(corpus, MID, "1% if units"))],
    ).id
    canonical.approve(db, identifier)
    llm = model([exit_claim(corpus, "Exit load is 1% within 1 year.")])
    draft = latest_draft(db, handle_question("exit load on HDFC Mid-cap?", llm, corpus))
    assert draft.routing_note["answered_from"] == f"explainer:{identifier}" and draft.citation_url == MID
    assert db.get(models.Explainer, identifier).reuse_count == 1


def test_pii_never_reaches_tables_or_the_model(corpus, db):
    llm = model([exit_claim(corpus)])
    question_id = handle_question("My PAN is ABCDE1234F, what is the exit load on HDFC Mid-cap?", llm, corpus)
    draft = latest_draft(db, question_id)
    assert draft.kind == "answer" and "Flagged: PII redacted" in draft.flags
    for table in Base.metadata.sorted_tables:
        rows = db.execute(text(f"SELECT t::text FROM {table.name} t")).scalars().all()
        assert not any("ABCDE1234F" in row for row in rows), table.name
    assert not any("ABCDE1234F" in call["prompt"] for call in llm.calls)
