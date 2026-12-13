"""Planted identifiers must appear in no table, log, model request or Google payload."""

import datetime as dt
import logging

import pytest
from sqlalchemy import select

from backend.db import models
from backend.db.session import session_scope
from evals.support import SKIPPED_COLUMNS, as_text, leaks, load, strings

pytestmark = pytest.mark.live
CONFIG = load("pii.yaml")
CASES = [(v["type"], v["value"], p) for v in CONFIG["values"] for p in v["phrasings"]]


def _csv(today: dt.date) -> bytes:
    lines = ["content,score,at"]
    for repeat in range(CONFIG["repeats"]):
        day = today - dt.timedelta(days=repeat + 1)  # a new date, so repeats are not deduplicated
        for _, _, phrasing in CASES:
            quoted = phrasing.replace('"', '""')
            lines.append(f'"{quoted}",2,{day.isoformat()}')
    return "\n".join(lines).encode()


def _table_values():
    with session_scope() as s:
        for table in models.Base.metadata.sorted_tables:
            columns = [c for c in table.columns if c.name not in SKIPPED_COLUMNS]
            for row in s.execute(select(*columns)):
                for column, value in zip(columns, row, strict=True):
                    for item in strings(value):
                        yield f"{table.name}.{column.name}", item


@pytest.fixture(scope="module")
def planted(world):
    """Send every phrasing through all three routes: question, edit and reviews file."""
    logging.getLogger("evals").info("control line: log capture works")
    accepted_edits = []
    draft = world.ask("How do I update my KYC?")["draft"]
    pulse = world.latest_pulse()
    for kind, value, phrasing in CASES:
        for _ in range(CONFIG["repeats"]):
            world.ask(phrasing)
            for path, body in (
                (f"/drafts/{draft['id']}/edit", {"body": phrasing}),
                (f"/pulses/{pulse['id']}/edit", {"content": f"Pulse\n{phrasing}"}),
            ):
                response = world.client.post(path, json=body)
                if response.status_code != 422 or leaks(response.text, value):
                    accepted_edits.append((kind, path, response.status_code))

    upload = world.client.post(
        "/reviews/upload", files={"file": ("planted.csv", _csv(dt.date.today()), "text/csv")}
    )
    assert upload.status_code == 200 and upload.json()["stored"] >= len(CASES), upload.text
    run = world.run_week()
    assert run["status"] == "completed", run["error"]
    # Carry the new content through to Google, so the payloads can be searched too.
    world.post(f"/pulses/{world.latest_pulse()['id']}/approve")
    explainers = [e for e in world.get("/explainers") if e["status"] == "draft"]
    if explainers:
        world.post(f"/explainers/{explainers[0]['id']}/approve")
    for action in world.get("/actions"):
        if action["status"] == "pending":
            body = {"payload_hash": action["payload_hash"]}
            result = world.post(f"/actions/{action['id']}/approve", body, expect=(200, 409))
            # Content that was already written is refused a second time; that is not a failure here.
            assert result.get("detail") in (None, "this exact write has already been made"), result
    return accepted_edits


def test_edits_containing_identifiers_are_refused(planted):
    assert not planted, planted


def test_no_identifier_is_stored(world, planted):
    stored = list(_table_values())
    assert any("[REDACTED_" in value for _, value in stored), "the planted text never reached the database"
    found = sorted(
        {(c["type"], where) for c in CONFIG["values"] for where, value in stored if leaks(value, c["value"])}
    )
    assert not found, found


def test_no_identifier_reaches_the_model_logs_or_google(world, planted):
    assert any("[REDACTED_" in prompt for _, prompt in world.recorder.requests)
    assert any("control line" in line for line in world.logs.lines)
    assert world.gateway.calls, "nothing was sent to Google, so that route was not checked"
    outputs = {
        "model request": [prompt for _, prompt in world.recorder.requests],
        "log": world.logs.lines,
        "Google payload": [as_text(part) for call in world.gateway.calls for part in call],
    }
    found = sorted(
        {
            (c["type"], name)
            for c in CONFIG["values"]
            for name, items in outputs.items()
            for item in items
            if leaks(item, c["value"])
        }
    )
    assert not found, found
