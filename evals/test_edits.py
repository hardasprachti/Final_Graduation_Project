"""One edit, approval or rejection changes its target and leaves one audit row. Nothing else moves."""

import pytest

from backend.db import models
from backend.db.session import session_scope
from backend.db.snapshot import diff, snapshot

pytestmark = pytest.mark.live


def _snapshot():
    with session_scope() as s:
        return snapshot(s)


def _changes(call) -> tuple[set, dict]:
    before = _snapshot()
    call()
    return diff(before, _snapshot()), before


def _assert_only(changes: set, before: dict, table: str, row_id: int, new_actions: bool = False):
    audits = [i for name, i in changes if name == "audit_events"]
    others = changes - {("audit_events", i) for i in audits} - {(table, row_id)}
    if new_actions:  # approving content queues its writes; it must not alter existing ones
        others = {(name, i) for name, i in others if name != "actions" or i in before["actions"]}
    assert (table, row_id) in changes and not others, f"also changed: {others}"
    assert len(audits) == 1 and audits[0] not in before["audit_events"]
    with session_scope() as s:
        assert s.get_one(models.AuditEvent, audits[0]).entity == f"{table}:{row_id}"


@pytest.mark.parametrize("decision", ["edit", "approve", "reject"])
def test_a_draft_decision_changes_only_that_draft(world, decision):
    draft = world.ask("How do I update my KYC?")["draft"]
    body = {"body": "Please submit the KYC modification form."} if decision == "edit" else None
    calls = len(world.gateway.calls)
    changes, before = _changes(lambda: world.post(f"/drafts/{draft['id']}/{decision}", body))
    _assert_only(changes, before, "drafts", draft["id"])
    assert len(world.gateway.calls) == calls


def test_pulse_and_explainer_decisions_change_only_their_target(world):
    pulse = world.latest_pulse()
    content = f"{pulse['content']}\nReviewed by support."
    changes, before = _changes(lambda: world.post(f"/pulses/{pulse['id']}/edit", {"content": content}))
    _assert_only(changes, before, "pulses", pulse["id"])

    explainer = world.latest_explainer()
    assert explainer["status"] == "draft", "this suite must see the explainer before it is approved"
    changes, before = _changes(lambda: world.post(f"/explainers/{explainer['id']}/approve"))
    _assert_only(changes, before, "explainers", explainer["id"], new_actions=True)

    changes, before = _changes(lambda: world.post(f"/pulses/{pulse['id']}/approve"))
    _assert_only(changes, before, "pulses", pulse["id"], new_actions=True)
    assert world.gateway.calls == []


def test_each_write_needs_its_own_approval(world):
    pending = [a for a in world.get("/actions") if a["status"] == "pending"]
    assert len(pending) >= 2, "approve a pulse and explainer first"
    approved, rejected = pending[0], pending[1]
    calls = len(world.gateway.calls)

    changes, before = _changes(
        lambda: world.post(f"/actions/{approved['id']}/approve", {"payload_hash": approved["payload_hash"]})
    )
    _assert_only(changes, before, "actions", approved["id"])
    assert len(world.gateway.calls) == calls + 1

    changes, before = _changes(lambda: world.post(f"/actions/{rejected['id']}/reject"))
    _assert_only(changes, before, "actions", rejected["id"])
    assert len(world.gateway.calls) == calls + 1
