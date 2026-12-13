import datetime as dt
import io
import logging
import re
import tempfile

import pytest
import respx
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from backend.actions.gateway import RecordingGateway
from backend.api.app import create_app
from backend.api.deps import get_gateway, get_index, get_llm
from backend.db import models
from backend.db.snapshot import diff, snapshot
from backend.llm.fake import FakeLLM
from backend.safety.pii import scrub
from backend.settings import get_settings
from backend.sources.index import Index
from backend.types import Classification
from tests.conftest import mock_pages

MID = "https://amc.example.org/hdfc-mid-cap"
KYC = "https://amfi.example.org/kyc"
PAN = "ABCDE1234F"
PASSWORD = "correct-horse"


@pytest.fixture(autouse=True)
def secrets(monkeypatch):
    settings = get_settings()
    for name, value in (("app_password", PASSWORD), ("session_secret", "s" * 32), ("cron_token", "cron-t")):
        monkeypatch.setattr(settings, name, type(settings.app_password)(value))
    monkeypatch.setattr(settings, "google_doc_id", "doc-1")
    monkeypatch.setattr(settings, "pulse_recipient", "growth@example.com")


@pytest.fixture
def gateway():
    return RecordingGateway()


@pytest.fixture
def llm():
    return FakeLLM(
        {"classify": Classification(intent="advice", scheme_id=None, fact_type="other", confidence=0.9)}
    )


@pytest.fixture
def anonymous(corpus, llm, gateway):
    app = create_app()
    app.dependency_overrides.update(
        {get_llm: lambda: llm, get_index: lambda: corpus, get_gateway: lambda: gateway}
    )
    with TestClient(app) as client:
        yield client


@pytest.fixture
def client(anonymous):
    assert anonymous.post("/auth/login", json={"password": PASSWORD}).status_code == 200
    return anonymous


def make_draft(db, body="Exit load is 1% if units are redeemed within 1 year."):
    question = models.Question(safe_text=scrub("exit load?").text, status="ready")
    db.add(question)
    db.flush()
    draft = models.Draft(
        question_id=question.id,
        kind="answer",
        body=scrub(body).text,
        citation_url=MID,
        footer_date=dt.date.today(),
        routing_note={"intent": "factual_fund"},
        flags=[],
    )
    db.add(draft)
    db.flush()
    found = Index().search(scrub("exit load").text, "hdfc_mid_cap", k=20)
    chunk = next(c for c in found if c.source_url == MID and "1% if units" in c.text)
    db.add(
        models.Claim(
            artifact_type="draft",
            artifact_id=draft.id,
            text=scrub(body).text,
            chunk_id=chunk.id,
            source_url=MID,
        )
    )
    db.commit()
    return draft


def make_run(db, bullets=2):
    run = models.Run(iso_week="2026-W50", status="completed")
    db.add(run)
    db.flush()
    pulse = models.Pulse(run_id=run.id, version=1, content=scrub("Pulse text").text)
    explainer = models.Explainer(
        run_id=run.id, content=scrub("facts").text, fact_type="exit_load", topic=scrub("exit load").text
    )
    db.add_all([pulse, explainer])
    db.flush()
    for position in range(bullets):
        db.add(
            models.ExplainerBullet(
                explainer_id=explainer.id,
                position=position,
                text=scrub("A fact.").text,
                source_url=MID if position % 2 else KYC,
                chunk_id=1,
            )
        )
    db.commit()
    return run, pulse, explainer


def test_every_endpoint_needs_a_session(anonymous):
    public = {("/health", "GET"), ("/auth/login", "POST")}
    checked = 0
    for path, operations in anonymous.app.openapi()["paths"].items():
        for method in (m.upper() for m in operations):
            if (path, method) in public:
                continue
            url = re.sub(r"\{\w+\}", "1", path)
            assert anonymous.request(method, url).status_code == 401, f"{method} {url}"
            checked += 1
    assert checked >= 20


def test_wrong_passwords_are_rate_limited(anonymous):
    codes = [anonymous.post("/auth/login", json={"password": "no"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]
    assert anonymous.post("/auth/login", json={"password": PASSWORD}).status_code == 429


def test_forged_cookie_is_rejected(anonymous):
    anonymous.cookies.set("session", "user.forged")
    assert anonymous.get("/questions").status_code == 401


def test_cron_token_may_start_and_poll_a_run(anonymous):
    header = {"Authorization": "Bearer cron-t"}
    assert anonymous.post("/runs/weekly", headers={"Authorization": "Bearer no"}).status_code == 401
    with respx.mock as router:
        mock_pages(router)
        started = anonymous.post("/runs/weekly", headers=header, json={"iso_week": "2026-W50"})
    assert started.status_code == 202
    run = anonymous.get(f"/runs/{started.json()['id']}", headers=header).json()
    assert run["status"] == "completed"
    assert anonymous.get("/questions", headers=header).status_code == 401


def test_submitting_a_question_returns_202_and_a_draft(client):
    response = client.post("/questions", json={"text": f"My PAN is {PAN}, should I invest?"})
    assert response.status_code == 202
    [question] = client.get("/questions").json()
    assert question["id"] == response.json()["id"] and PAN not in question["text"]
    assert question["draft"]["kind"] == "refusal"
    assert question["draft"]["rendered"].endswith(f"Last updated from sources: {dt.date.today()}")


@pytest.mark.parametrize("action,status", [("approve", "approved"), ("reject", "rejected")])
def test_draft_decisions_change_only_that_draft(client, db, gateway, action, status):
    draft, _ = make_draft(db), make_draft(db)
    before = snapshot(db)
    assert client.post(f"/drafts/{draft.id}/{action}").status_code == 200
    changed = diff(before, snapshot(db))
    assert {table for table, _ in changed} == {"drafts", "audit_events"} and ("drafts", draft.id) in changed
    assert len(changed) == 2 and gateway.calls == []
    db.expire_all()
    assert db.get(models.Draft, draft.id).status == status


def test_edit_changes_only_that_draft_and_keeps_the_previous_text(client, db):
    draft, _ = make_draft(db), make_draft(db)
    before = snapshot(db)
    response = client.post(f"/drafts/{draft.id}/edit", json={"body": "The exit load is 1% within 1 year."})
    assert response.status_code == 200 and response.json()["warnings"] == []
    changed = diff(before, snapshot(db))
    assert len(changed) == 2 and ("drafts", draft.id) in changed
    db.expire_all()
    edited = db.get(models.Draft, draft.id)
    assert edited.version == 2 and edited.status == "pending"
    assert edited.routing_note["previous"] == ["Exit load is 1% if units are redeemed within 1 year."]


def test_edit_with_a_wrong_number_is_saved_with_a_warning(client, db):
    draft = make_draft(db)
    response = client.post(f"/drafts/{draft.id}/edit", json={"body": "The exit load is 7%."})
    assert response.status_code == 200 and "7" in response.json()["warnings"][0]
    assert client.get("/claims").json()[0]["edited"] is True


@pytest.mark.parametrize(
    "payload",
    [
        {"body": f"Your PAN {PAN} is noted."},
        {"body": "See https://blog.example.com/x for more."},
        {"body": "Fine.", "citation_url": "https://blog.example.com/x"},
        {"body": "One. Two. Three. Four."},
        {"body": 12345, "extra": PAN},
        {"body": PAN * 1000},
    ],
)
def test_blocked_edits_change_nothing_and_never_echo_input(client, db, caplog, payload):
    draft = make_draft(db)
    before = snapshot(db)
    with caplog.at_level(logging.DEBUG):
        response = client.post(f"/drafts/{draft.id}/edit", json=payload)
    assert response.status_code == 422
    assert PAN not in response.text and PAN not in caplog.text
    assert diff(before, snapshot(db)) == set()


def test_bad_json_and_query_pii_are_refused_without_echo(client):
    response = client.post(
        "/questions", content=f'{{"text": "{PAN}"', headers={"content-type": "application/json"}
    )
    assert response.status_code == 422 and PAN not in response.text
    response = client.get(f"/questions?pan={PAN}")
    assert response.status_code == 400 and PAN not in response.text


def test_log_handlers_scrub(client):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logging.getLogger().addHandler(handler)
    try:
        from backend.api.app import protect_logs

        protect_logs()
        logging.getLogger("anything").warning("user sent %s", f"PAN {PAN}")
    finally:
        logging.getLogger().removeHandler(handler)
    assert PAN not in stream.getvalue() and "REDACTED" in stream.getvalue()
    assert logging.getLogger("uvicorn.access").disabled


def test_pulse_approval_creates_actions_and_writes_nothing(client, db, gateway):
    _, pulse, explainer = make_run(db)
    assert client.post(f"/pulses/{pulse.id}/approve").status_code == 200
    assert [a["type"] for a in client.get("/actions").json()] == ["gdoc_append_pulse"]
    assert client.post(f"/explainers/{explainer.id}/approve").status_code == 200
    actions = client.get("/actions").json()
    assert len(actions) == 3 and gateway.calls == []
    db.expire_all()
    assert db.get(models.Explainer, explainer.id).status == "active"

    first = actions[0]
    wrong = client.post(f"/actions/{first['id']}/approve", json={"payload_hash": "0"})
    assert wrong.status_code == 409 and gateway.calls == []
    done = client.post(f"/actions/{first['id']}/approve", json={"payload_hash": first["payload_hash"]})
    assert done.json()["status"] == "executed" and len(gateway.calls) == 1
    assert client.post(f"/actions/{actions[1]['id']}/reject").json()["status"] == "rejected"
    assert len(gateway.calls) == 1


def test_pulse_over_250_words_cannot_be_saved_or_approved(client, db):
    _, pulse, _ = make_run(db)
    assert client.post(f"/pulses/{pulse.id}/edit", json={"content": "word " * 251}).status_code == 422
    pulse.content = scrub("word " * 251).text
    db.commit()
    assert client.post(f"/pulses/{pulse.id}/approve").status_code == 422
    assert client.get("/actions").json() == []


def test_editing_an_approved_pulse_resets_its_action(client, db):
    _, pulse, _ = make_run(db)
    client.post(f"/pulses/{pulse.id}/approve")
    [before] = client.get("/actions").json()
    assert client.post(f"/pulses/{pulse.id}/edit", json={"content": "New text"}).status_code == 200
    [after] = client.get("/actions").json()
    assert after["payload"] == {"text": "New text\n"} and after["payload_hash"] != before["payload_hash"]


def test_explainer_with_seven_bullets_cannot_be_saved_or_approved(client, db):
    _, _, explainer = make_run(db, bullets=7)
    assert client.post(f"/explainers/{explainer.id}/approve").status_code == 422
    bullets = [{"text": "A fact.", "source_url": MID if i % 2 else KYC, "chunk_id": 1} for i in range(7)]
    assert client.post(f"/explainers/{explainer.id}/edit", json={"bullets": bullets}).status_code == 422
    assert client.post(f"/explainers/{explainer.id}/edit", json={"bullets": bullets[:2]}).status_code == 200
    assert client.post(f"/explainers/{explainer.id}/approve").status_code == 200
    [shown] = client.get("/explainers").json()
    assert len(shown["bullets"]) == 2 and shown["status"] == "active" and shown["reuse_count"] == 0
    assert client.post(f"/explainers/{explainer.id}/withdraw").json()["status"] == "retired"


def test_upload_pulse_themes_and_sources(client, db):
    good = client.post("/reviews/upload", files={"file": ("r.csv", b"content,score,at\nok,5,2026-12-01\n")})
    assert good.status_code == 200 and good.json()["stored"] == 1
    bad = client.post("/reviews/upload", files={"file": ("r.csv", b"content,at\nx,2026-12-01\n")})
    assert bad.status_code == 422 and "rating" in bad.text
    run, pulse, _ = make_run(db)
    theme = models.Theme(
        run_id=run.id, label=scrub("KYC").text, description=scrub("d").text, review_count=1, rank=1
    )
    db.add(theme)
    db.flush()
    db.add(models.ThemeReview(theme_id=theme.id, review_id=db.query(models.Review).one().id))
    db.commit()
    shown = client.get(f"/pulses/{pulse.id}").json()
    assert shown["themes"][0]["label"] == "KYC" and shown["iso_week"] == "2026-W50"
    assert client.get("/pulses").json()[0]["id"] == pulse.id
    assert client.get(f"/themes/{theme.id}/reviews").json()[0]["text"] == "ok"
    assert {s["url"] for s in client.get("/sources").json()} >= {MID, KYC}
    assert client.get("/claims").json() == []
    assert client.get("/runs").json()[0]["id"] == run.id
    assert client.get("/pulses/999").status_code == 404


def test_a_forged_forwarding_header_does_not_reset_the_login_limit(corpus, monkeypatch):
    """Deployed behind a proxy: the visitor writes the first address, the proxy appends the last."""
    monkeypatch.setattr(get_settings(), "trust_proxy", True, raising=False)
    proxied = ProxyHeadersMiddleware(create_app(), trusted_hosts="*")
    with TestClient(proxied) as client:
        codes = [
            client.post(
                "/auth/login",
                json={"password": "no"},
                headers={"x-forwarded-for": f"10.0.0.{attempt}, 203.0.113.7"},
            ).status_code
            for attempt in range(6)
        ]
    assert codes == [401] * 5 + [429]


@pytest.fixture
def disk_writes(monkeypatch):
    """Counts uploads that overflow from memory into a temporary file."""
    writes = []
    original = tempfile.SpooledTemporaryFile.rollover

    def rollover(self):
        writes.append(1)
        original(self)

    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", rollover)
    return writes


def test_a_large_reviews_file_is_never_written_to_disk(client, disk_writes):
    """Raw reviews hold names and personal numbers until they are scrubbed, so they stay in memory."""
    rows = "".join(f"{'slow app ' * 500}{n},2,2026-12-01\n" for n in range(300))
    data = f"content,score,at\n{rows}".encode()
    assert len(data) > 1_000_000
    response = client.post("/reviews/upload", files={"file": ("r.csv", data)})
    assert response.status_code == 200 and response.json()["stored"] == 300
    assert disk_writes == []


def test_an_oversized_upload_is_refused_before_it_is_read(client, disk_writes):
    response = client.post("/reviews/upload", files={"file": ("r.csv", b"x" * 11_000_000)})
    assert response.status_code == 413
    assert disk_writes == []
