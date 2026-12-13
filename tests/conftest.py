"""Tests use their own database, so development data is never touched."""

import os

import pytest
from sqlalchemy import create_engine, text

TEST_DB_URL = "postgresql+psycopg://groww:groww@localhost:5432/groww_test"
os.environ["DATABASE_URL"] = TEST_DB_URL


@pytest.fixture(scope="session")
def engine():
    from alembic import command
    from alembic.config import Config

    from backend.settings import ROOT

    admin = create_engine(TEST_DB_URL.rsplit("/", 1)[0] + "/groww", isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = 'groww_test'")):
            conn.execute(text("CREATE DATABASE groww_test"))
    admin.dispose()
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    engine = create_engine(TEST_DB_URL)
    yield engine
    engine.dispose()


@pytest.fixture
def db(engine):
    """Every session in the test joins one transaction that is rolled back."""
    from backend.db import session as db_session

    connection = engine.connect()
    transaction = connection.begin()
    db_session.configure(bind=connection, join_transaction_mode="create_savepoint")
    with db_session.session_scope() as s:
        yield s
    db_session.reset()
    transaction.rollback()
    connection.close()


@pytest.fixture
def committed_db(engine):
    """Real commits, for concurrency tests; tables are emptied afterwards."""
    from backend.db import session as db_session
    from backend.db.models import Base

    db_session.reset()
    yield
    with engine.begin() as conn:
        names = ", ".join(t.name for t in Base.metadata.sorted_tables)
        conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


FIXTURES = __import__("pathlib").Path(__file__).parent / "fixtures"


@pytest.fixture
def test_sources(monkeypatch):
    """Point the allowlist at the made-up fixture sources."""
    from backend.settings import get_settings

    monkeypatch.setattr(get_settings(), "sources_config", FIXTURES / "sources.yaml")
    return FIXTURES / "sources.yaml"


PAGES = {
    "https://amc.example.org/hdfc-mid-cap": "mid_cap.html",
    "https://amc.example.org/hdfc-small-cap": "small_cap.html",
    "https://amfi.example.org/kyc": "kyc.html",
    "https://investor.sebi.gov.in/": "sebi.html",
}


def mock_pages(router, overrides: dict | None = None):
    import httpx

    for url, name in PAGES.items():
        response = (overrides or {}).get(url) or httpx.Response(200, content=(FIXTURES / name).read_bytes())
        router.get(url).mock(return_value=response)


@pytest.fixture
def corpus(db, test_sources):
    """The fixture pages, fetched, chunked and embedded into the test database."""
    import respx

    from backend.sources.index import Index
    from backend.sources.refresh import refresh_all

    with respx.mock as router:
        mock_pages(router)
        report = refresh_all()
    assert not report.failed
    return Index()
