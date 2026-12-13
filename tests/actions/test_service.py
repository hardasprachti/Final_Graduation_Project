import threading
import time

import pytest

from backend.actions.gateway import RecordingGateway
from backend.actions.service import (
    ApprovalError,
    approve_and_execute,
    on_content_approved,
    refresh_actions,
    reject,
)
from backend.db import models
from backend.db.session import session_scope
from backend.db.snapshot import diff, snapshot
from backend.safety.pii import scrub
from backend.settings import get_settings


@pytest.fixture(autouse=True)
def destinations(monkeypatch):
    monkeypatch.setattr(get_settings(), "google_doc_id", "doc-1")
    monkeypatch.setattr(get_settings(), "pulse_recipient", "growth@example.com")


def make_run(s, explainer_status="draft", pulse_status="approved"):
    run = models.Run(iso_week="2026-W50", version=1, status="completed")
    s.add(run)
    s.flush()
    s.add(models.Pulse(run_id=run.id, version=1, content=scrub("Pulse text").text, status=pulse_status))
    if explainer_status:
        explainer = models.Explainer(
            run_id=run.id, version=1, content=scrub("fact").text, status=explainer_status,
            fact_type="exit_load", topic=scrub("exit load").text,
        )
        s.add(explainer)
        s.flush()
        s.add(models.ExplainerBullet(explainer_id=explainer.id, position=0, text=scrub("Fact one.").text,
                                     source_url="https://amc.example.org/a", chunk_id=1))
    s.flush()
    return run


def actions(s):
    return {a.type: a for a in s.query(models.Action).order_by(models.Action.id)}


def test_only_approved_content_becomes_actions(db):
    run = make_run(db)
    on_content_approved(db, run.id)
    assert list(actions(db)) == ["gdoc_append_pulse"]
    db.query(models.Explainer).one().status = "active"
    on_content_approved(db, run.id)
    created = actions(db)
    assert set(created) == {"gdoc_append_pulse", "gdoc_append_explainer", "gmail_create_draft"}
    assert created["gdoc_append_pulse"].target == "doc-1"
    assert created["gmail_create_draft"].target == "growth@example.com"
    assert "Fact one. (https://amc.example.org/a)" in created["gmail_create_draft"].payload["body"]
    assert on_content_approved(db, run.id) == []


def test_unapproved_pulse_creates_nothing(db):
    run = make_run(db, explainer_status=None, pulse_status="pending")
    assert on_content_approved(db, run.id) == []


def test_creating_actions_writes_nothing_and_approving_one_writes_once(db):
    gateway = RecordingGateway()
    run = make_run(db, explainer_status="active")
    on_content_approved(db, run.id)
    assert gateway.calls == []
    target = actions(db)["gdoc_append_pulse"]
    assert approve_and_execute(db, target.id, target.payload_hash, gateway) == "executed"
    assert gateway.calls == [("append_doc", "doc-1", "Pulse text\n")]
    others = {a.status for t, a in actions(db).items() if t != "gdoc_append_pulse"}
    assert others == {"pending"} and actions(db)["gdoc_append_pulse"].result_ref
    assert approve_and_execute(db, target.id, target.payload_hash, gateway) == "executed"
    assert len(gateway.calls) == 1


def pulse_action(db):
    run = make_run(db, explainer_status=None)
    on_content_approved(db, run.id)
    return run, actions(db)["gdoc_append_pulse"]


def test_wrong_hash_is_refused(db):
    gateway = RecordingGateway()
    _, action = pulse_action(db)
    with pytest.raises(ApprovalError):
        approve_and_execute(db, action.id, "not-the-hash", gateway)
    assert gateway.calls == [] and action.status == "pending"


def test_editing_content_returns_actions_to_pending_with_a_new_hash(db):
    run, action = pulse_action(db)
    old_hash = action.payload_hash
    action.status = "approved"
    db.query(models.Pulse).one().content = scrub("Edited").text
    refresh_actions(db, run.id)
    db.refresh(action)
    assert action.status == "pending" and action.payload_hash != old_hash
    assert action.payload == {"text": "Edited\n"}
    with pytest.raises(ApprovalError):
        approve_and_execute(db, action.id, old_hash, RecordingGateway())


def test_the_same_write_is_never_executed_twice(db):
    gateway = RecordingGateway()
    _, action = pulse_action(db)
    approve_and_execute(db, action.id, action.payload_hash, gateway)
    again = models.Action(run_id=action.run_id, type=action.type, target=action.target,
                          payload=action.payload, payload_hash=action.payload_hash)
    db.add(again)
    db.flush()
    with pytest.raises(ApprovalError):
        approve_and_execute(db, again.id, again.payload_hash, gateway)
    assert len(gateway.calls) == 1


def test_unconfigured_destination_is_refused(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "google_doc_id", "")
    _, action = pulse_action(db)
    with pytest.raises(ApprovalError):
        approve_and_execute(db, action.id, action.payload_hash, RecordingGateway())


def test_gateway_failure_is_not_retried(db):
    class Failing(RecordingGateway):
        def append_doc(self, document_id, text):
            super().append_doc(document_id, text)
            raise TimeoutError

    gateway = Failing()
    _, action = pulse_action(db)
    assert approve_and_execute(db, action.id, action.payload_hash, gateway) == "failed"
    assert approve_and_execute(db, action.id, action.payload_hash, gateway) == "failed"
    assert len(gateway.calls) == 1


def test_reject_changes_only_that_row(db):
    run = make_run(db, explainer_status="active")
    on_content_approved(db, run.id)
    target = actions(db)["gmail_create_draft"]
    before = snapshot(db)
    reject(db, target.id)
    assert diff(before, snapshot(db)) == {("actions", target.id)}
    assert target.status == "rejected"


def test_two_approvals_at_once_write_once(committed_db):
    class Slow(RecordingGateway):
        def append_doc(self, document_id, text):
            time.sleep(0.3)
            return super().append_doc(document_id, text)

    gateway = Slow()
    with session_scope() as s:
        _, action = pulse_action(s)
        action_id, digest = action.id, action.payload_hash
    barrier = threading.Barrier(2)

    def approve():
        with session_scope() as s:
            s.get_one(models.Action, action_id)  # both see it as pending
            barrier.wait()
            approve_and_execute(s, action_id, digest, gateway)

    threads = [threading.Thread(target=approve) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert len(gateway.calls) == 1
    with session_scope() as s:
        assert s.get_one(models.Action, action_id).status == "executed"
