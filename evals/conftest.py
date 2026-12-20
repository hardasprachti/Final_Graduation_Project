"""Assembles the whole system once on its own database, with the real model and a fake Google.

Run with `python -m pytest evals -m live`, on its own: it uses a different database from tests/.
"""

import datetime as dt
import logging
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DB_URL = "postgresql+psycopg://groww:groww@localhost:5432/groww_eval"
FIXTURE_SOURCES = ROOT / "tests" / "fixtures" / "sources.yaml"
FIXTURE_PAGES = {
    "https://amc.example.org/hdfc-mid-cap": "mid_cap.html",
    "https://amc.example.org/hdfc-small-cap": "small_cap.html",
    "https://amfi.example.org/kyc": "kyc.html",
    "https://investor.sebi.gov.in/": "sebi.html",
}
PASSWORD = "eval-password"


def _has_scheme_pages() -> bool:
    configured = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    return any(source.get("scheme_id") for source in configured["sources"])


USE_FIXTURES = not _has_scheme_pages()
CORPUS = "made-up fixture pages (tests/fixtures)" if USE_FIXTURES else "config/sources.yaml"
os.environ.update(
    DATABASE_URL=DB_URL,
    APP_PASSWORD=PASSWORD,
    SESSION_SECRET="e" * 32,
    GOOGLE_DOC_ID="eval-doc",
    PULSE_RECIPIENT="eval-recipient@example.com",
)
if USE_FIXTURES:
    os.environ["SOURCES_CONFIG"] = str(FIXTURE_SOURCES)

import pytest  # noqa: E402
import respx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from evals import report, support  # noqa: E402

RESULTS: dict[str, str] = {}


class Probe(BaseModel):
    ok: bool


def _fresh_database() -> None:
    from alembic import command
    from alembic.config import Config

    from backend.db import session as db_session
    from backend.settings import get_settings

    # Dropping a database is destructive: only ever the one made for this.
    assert get_settings().database_url == DB_URL, "run the evaluations on their own"
    admin = create_engine(DB_URL.rsplit("/", 1)[0] + "/groww", isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text("DROP DATABASE IF EXISTS groww_eval WITH (FORCE)"))
        conn.execute(text("CREATE DATABASE groww_eval"))
    admin.dispose()
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    db_session.reset()


def _mock_fixture_pages():
    import httpx

    router = respx.mock(assert_all_called=False)
    for url, name in FIXTURE_PAGES.items():
        page = (ROOT / "tests" / "fixtures" / name).read_bytes()
        router.get(url).mock(return_value=httpx.Response(200, content=page))
    router.route().pass_through()  # the model API stays real
    router.start()
    return router


@pytest.fixture(scope="session")
def world():
    from backend.actions.gateway import RecordingGateway
    from backend.api.app import create_app
    from backend.api.deps import get_gateway, get_llm
    from backend.llm import build_client
    from backend.llm.client import LLMError
    from backend.safety.pii import scrub
    from backend.sources.index import Index
    from backend.sources.refresh import refresh_all

    recorder = support.Recorder(build_client())
    try:
        recorder.complete(
            task="probe",
            system="Answer with ok=true.",
            prompt=scrub("ready").text,
            schema=Probe,
            effort="low",
        )
    except LLMError as error:
        hint = "Set the key for LLM_PROVIDER (ANTHROPIC_API_KEY or GEMINI_API_KEY)."
        pytest.exit(f"no model access ({error}). {hint}", 2)

    _fresh_database()
    pages = _mock_fixture_pages() if USE_FIXTURES else None
    logs = support.LogCapture()
    logging.getLogger().addHandler(logs)
    logging.getLogger().setLevel(logging.INFO)
    gateway = RecordingGateway()
    app = create_app()
    app.dependency_overrides.update({get_llm: lambda: recorder, get_gateway: lambda: gateway})
    support.FINDINGS.recorder, support.FINDINGS.corpus = recorder, CORPUS
    with TestClient(app) as client:
        system = support.World(client, recorder, gateway, logs, Index(), CORPUS)
        system.post("/auth/login", {"password": PASSWORD})
        refreshed = refresh_all()
        assert not refreshed.failed, f"sources failed to load: {refreshed.failed}"
        csv_file = ("reviews.csv", support.shifted_reviews(dt.date.today()), "text/csv")
        upload = client.post("/reviews/upload", files={"file": csv_file})
        assert upload.status_code == 200, upload.text
        system.first_run = system.run_week()
        system.actions_after_first_run = len(system.get("/actions"))
        if system.get("/pulses"):
            system.first_pulse = system.latest_pulse()
        seeded = yaml.safe_load((ROOT / "config" / "questions_seed.yaml").read_text(encoding="utf-8"))
        for question in [*seeded, *support.load("questions.yaml")]:
            system.seeded.append(system.ask(question)["id"])
        yield system
    logging.getLogger().removeHandler(logs)
    if pages:
        pages.stop()


def pytest_runtest_logreport(report):
    if report.when == "call" or report.outcome != "passed":
        RESULTS[report.nodeid] = report.outcome


def pytest_sessionfinish(session):
    if support.FINDINGS.recorder and RESULTS:
        target = Path(os.environ.get("EVAL_REPORT", ROOT / "evals" / "results.md"))
        report.write(target, RESULTS, support.FINDINGS)
