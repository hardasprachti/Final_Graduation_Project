import pytest
from sqlalchemy.exc import StatementError

from backend.db import models
from backend.db.repo import audit
from backend.db.snapshot import diff, snapshot
from backend.safety.pii import SafeText, scrub


def test_plain_str_is_rejected(db):
    db.add(models.Question(safe_text="what is the exit load"))
    with pytest.raises(StatementError) as exc:
        db.flush()
    assert isinstance(exc.value.orig, TypeError)
    db.rollback()


def test_scrubbed_text_is_saved_and_loads_as_safe_text(db):
    question = models.Question(safe_text=scrub("PAN ABCDE1234F exit load?").text)
    db.add(question)
    db.flush()
    db.expire(question)
    assert isinstance(question.safe_text, SafeText)
    assert "ABCDE1234F" not in question.safe_text


def test_json_payload_with_pii_is_rejected(db):
    db.add(models.Action(type="gdoc_append_pulse", target="doc", payload={"text": "PAN ABCDE1234F"},
                         payload_hash="x"))
    with pytest.raises(StatementError):
        db.flush()
    db.rollback()


def test_json_payload_with_official_links_and_counts_is_allowed(db):
    text = "1234 reviews. See https://www.sebi.gov.in/doc/1234567.pdf"
    db.add(models.Action(type="gdoc_append_pulse", target="doc", payload={"text": text}, payload_hash="x"))
    db.flush()


def test_diff_reports_only_the_changed_row(db):
    question = models.Question(safe_text=scrub("exit load?").text)
    db.add(question)
    db.flush()
    drafts = [
        models.Draft(question_id=question.id, version=1, kind="answer", body=scrub("a").text,
                     citation_url="https://example.org", routing_note={}, flags=[])
        for _ in range(2)
    ]
    db.add_all(drafts)
    db.flush()
    before = snapshot(db)
    drafts[0].status = "approved"
    db.flush()
    assert diff(before, snapshot(db)) == {("drafts", drafts[0].id)}


def test_diff_reports_added_and_removed_rows(db):
    before = snapshot(db)
    audit(db, "tester", "drafts:1", {"a": 1}, {"a": 2})
    db.flush()
    changed = diff(before, snapshot(db))
    assert [table for table, _ in changed] == ["audit_events"]
    assert diff(snapshot(db), before) == changed
