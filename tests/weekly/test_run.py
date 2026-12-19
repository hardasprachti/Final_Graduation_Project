import datetime as dt

import httpx
import pytest
import respx

from backend.agents.reviewer import Verdict
from backend.db import models
from backend.link import canonical, repeat
from backend.llm.client import LLMError
from backend.llm.fake import FakeLLM
from backend.safety.pii import scrub
from backend.types import Classification
from backend.weekly.explainer import ExplainerBulletDraft, ExplainerDraft
from backend.weekly.ingest import ingest_csv
from backend.weekly.pulse import PulseWriting
from backend.weekly.run import STEPS, run_weekly
from backend.weekly.themes import Assignment, Assignments, Confusion, ThemeList, ThemeSpec
from tests.conftest import mock_pages

MID = "https://amc.example.org/hdfc-mid-cap"
WEEK = "2026-W50"
# A fixed moment inside WEEK: a finished week only counts questions up to its end,
# so using the real clock here would make this test fail once WEEK is in the past.
IN_WEEK = dt.datetime(2026, 12, 10, 12, 0, tzinfo=dt.UTC)
CSV = (
    b"content,score,at\nKYC is pending,1,2026-12-08\nExit load surprised me,2,2026-12-09\n"
    b"KYC rejected twice,1,2026-12-10\n"
)


@pytest.fixture(autouse=True)
def pages():
    with respx.mock as router:
        mock_pages(router)
        yield router


def model(corpus, db, **overrides):
    ids = [r.id for r in db.query(models.Review).order_by(models.Review.id)]
    found = corpus.search(scrub("exit load").text, "hdfc_mid_cap", k=20)
    mid = next(c.id for c in found if c.source_url == MID and "1% if units" in c.text)
    kyc = next(c.id for c in found if c.source_url.endswith("/kyc") and "fee charged" in c.text)
    labels = ["KYC", "Exit load", "KYC"]
    replies = {
        "propose_themes": ThemeList(themes=[ThemeSpec(label=x, description=x) for x in ("KYC", "Exit load")]),
        "assign": Assignments(
            assignments=[Assignment(review_id=i, label=x) for i, x in zip(ids, labels, strict=False)]
        ),
        "confusion": Confusion(
            summary="exit load", fact_type="exit_load", scheme_id="hdfc_mid_cap", review_ids=[ids[1]]
        ),
        "pulse": PulseWriting(
            quote_review_ids=ids, action_ideas=["Show fees.", "Show status.", "Add alerts."]
        ),
        "explainer": ExplainerDraft(
            bullets=[
                ExplainerBulletDraft(text="Exit load is 1% within 1 year.", chunk_id=mid),
                ExplainerBulletDraft(text="An exit load is a fee.", chunk_id=kyc),
            ]
        ),
        "review": Verdict(verdict="pass", reasons=[]),
    }
    replies.update(overrides)
    return FakeLLM(replies)


def tasks(llm):
    return [c["task"] for c in llm.calls]


def get_run(db, run_id):
    db.expire_all()
    return db.get(models.Run, run_id)


def test_full_run_reaches_the_gate(corpus, db):
    ingest_csv(db, CSV)
    for _ in range(5):
        question = models.Question(safe_text=scrub("mid cap exit load?").text)
        db.add(question)
        db.flush()
        c = Classification(
            intent="factual_fund", scheme_id="hdfc_mid_cap", fact_type="exit_load", confidence=1
        )
        repeat.record(db, question.id, c, question.safe_text, IN_WEEK)
    run = get_run(db, run_weekly(WEEK, model(corpus, db), corpus))
    assert (run.status, run.version) == ("completed", 1), run.error
    assert run.steps == {name: "done" for name in STEPS}
    pulse = db.query(models.Pulse).filter_by(run_id=run.id).one()
    assert "KYC: 2 reviews" in pulse.content and "asked 5 times" in pulse.content and pulse.flags == []
    themes = db.query(models.Theme).filter_by(run_id=run.id).order_by(models.Theme.rank).all()
    assert [(t.label, t.review_count, t.rank) for t in themes] == [("KYC", 2, 1), ("Exit load", 1, 2)]
    assert db.query(models.ThemeReview).filter_by(theme_id=themes[0].id).count() == 2
    explainer = db.query(models.Explainer).filter_by(run_id=run.id).one()
    assert explainer.status == "draft"
    claims = db.query(models.Claim).filter_by(artifact_type="explainer", artifact_id=explainer.id).all()
    assert len(claims) == 2 and {c.source_url for c in claims} == {MID, "https://amfi.example.org/kyc"}
    assert db.query(models.Action).count() == 0  # nothing is queued for writing before approval


def test_no_official_explainer_is_said_in_the_pulse(corpus, db):
    ingest_csv(db, CSV)
    llm = model(corpus, db, explainer=ExplainerDraft(bullets=[]))
    run = get_run(db, run_weekly(WEEK, llm, corpus))
    assert run.status == "completed", run.error
    assert "No official explainer is available" in db.query(models.Pulse).one().content
    assert db.query(models.Explainer).count() == 0


def test_a_failed_run_resumes_at_the_failed_step(corpus, db):
    ingest_csv(db, CSV)
    failing = model(corpus, db, pulse=LLMError("down"))
    run = get_run(db, run_weekly(WEEK, failing, corpus))
    assert (run.status, run.step, run.steps["pulse"]) == ("failed", "pulse", "failed")
    again = model(corpus, db)
    resumed = get_run(db, run_weekly(WEEK, again, corpus))
    assert (resumed.id, resumed.status) == (run.id, "completed")
    assert "propose_themes" not in tasks(again) and tasks(again)[0] == "pulse"


def test_rerun_creates_a_new_version_and_cancels_unexecuted_actions(corpus, db):
    ingest_csv(db, CSV)
    first = run_weekly(WEEK, model(corpus, db), corpus)
    for status in ("pending", "approved", "executed"):
        db.add(
            models.Action(
                run_id=first,
                type="gdoc_append_pulse",
                target="d",
                payload={},
                payload_hash="h",
                status=status,
            )
        )
    db.commit()
    second = get_run(db, run_weekly(WEEK, model(corpus, db), corpus))
    assert (second.version, second.id != first) == (2, True)
    statuses = [a.status for a in db.query(models.Action).order_by(models.Action.id)]
    assert statuses == ["cancelled", "cancelled", "executed"]
    assert db.query(models.Pulse).filter_by(run_id=first).one().status == "superseded"


def test_a_changed_source_marks_explainers_stale(corpus, db, pages):
    ingest_csv(db, CSV)
    old = canonical.create(
        db,
        run_id=None,
        version=1,
        fact_type="exit_load",
        scheme_id="hdfc_mid_cap",
        topic=scrub("old").text,
        bullets=[canonical.Bullet("x", MID, 1)],
    ).id
    canonical.approve(db, old)
    llm = model(corpus, db)
    pages.get(MID).mock(
        return_value=httpx.Response(
            200, content=b"<html><body><h2>Exit load</h2><p>New rule.</p></body></html>"
        )
    )
    run_weekly(WEEK, llm, corpus)
    db.expire_all()
    assert db.get(models.Explainer, old).status == "stale"


def test_no_reviews_still_completes(corpus, db):
    run = get_run(db, run_weekly(WEEK, FakeLLM(), corpus))
    assert run.status == "completed", run.error
    assert "No reviews" in db.query(models.Pulse).one().content
