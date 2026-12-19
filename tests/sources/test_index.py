import datetime as dt

import httpx
import respx
import yaml

from backend.db import models
from backend.link import canonical
from backend.link.canonical import Bullet
from backend.safety.pii import scrub
from backend.settings import get_settings
from backend.sources import refresh
from backend.sources.embed import embed
from tests.conftest import mock_pages

MID = "https://amc.example.org/hdfc-mid-cap"
KYC = "https://amfi.example.org/kyc"


def q(text):
    return scrub(text).text


def test_embed_returns_384_dimensions():
    vectors = embed(["exit load", "expense ratio"])
    assert [len(v) for v in vectors] == [384, 384]


def test_search_returns_the_right_scheme_first(corpus):
    results = corpus.search(q("exit load"), "hdfc_mid_cap")
    assert results[0].source_url == MID and "1% if units" in results[0].text
    assert results[0].scheme_id == "hdfc_mid_cap" and results[0].title == "HDFC Mid Cap Fund"
    assert results[0].last_checked_at == dt.date.today()
    assert {r.scheme_id for r in results} <= {"hdfc_mid_cap", None}


def test_search_without_a_scheme_returns_only_general_pages(corpus):
    results = corpus.search(q("expense ratio"), None)
    assert results and {r.scheme_id for r in results} == {None}


def test_get_and_source_date(corpus):
    first = corpus.search(q("KYC update"), None)[0]
    assert corpus.get(first.id) == first
    assert corpus.get(10_000_000) is None
    assert corpus.source_date(KYC) == dt.date.today()
    assert corpus.source_date("https://nowhere.example.org/") is None


def _refresh(overrides=None):
    with respx.mock as router:
        mock_pages(router, overrides)
        return refresh.refresh_all()


def test_unchanged_content_only_advances_the_check_date(corpus, monkeypatch):
    later = dt.date.today() + dt.timedelta(days=3)
    monkeypatch.setattr(refresh, "today", lambda: later)
    report = _refresh()
    assert report.changed == [] and report.failed == []
    assert corpus.source_date(MID) == later


def test_changed_content_is_reindexed(corpus):
    page = b"<html><body><h2>Exit load</h2><p>Exit load of 3% within 90 days.</p></body></html>"
    report = _refresh({MID: httpx.Response(200, content=page)})
    assert report.changed == [MID]
    assert "3% within 90 days" in corpus.search(q("exit load"), "hdfc_mid_cap")[0].text


def test_failed_fetch_keeps_old_chunks_and_date(corpus, db, monkeypatch):
    monkeypatch.setattr(refresh, "today", lambda: dt.date.today() + dt.timedelta(days=3))
    report = _refresh({MID: httpx.Response(500)})
    assert report.failed == [MID]
    assert corpus.source_date(MID) == dt.date.today()
    assert "1% if units" in corpus.search(q("exit load"), "hdfc_mid_cap")[0].text
    assert db.query(models.SourceRow).filter_by(url=MID).one().status == "failed"


def test_a_page_with_no_text_counts_as_failed(corpus):
    report = _refresh({MID: httpx.Response(200, content=b"<html><body></body></html>")})
    assert report.failed == [MID]
    assert corpus.search(q("exit load"), "hdfc_mid_cap")[0].source_url == MID


def test_sources_removed_from_the_allowlist_are_dropped(corpus, db, monkeypatch, tmp_path):
    from backend.settings import get_settings
    from tests.conftest import FIXTURES

    text = (FIXTURES / "sources.yaml").read_text(encoding="utf-8")
    start = text.index("  - url: https://amc.example.org/hdfc-mid-cap")
    end = text.index("  - url: https://amc.example.org/hdfc-small-cap")
    trimmed = tmp_path / "sources.yaml"
    trimmed.write_text(text[:start] + text[end:], encoding="utf-8")
    monkeypatch.setattr(get_settings(), "sources_config", trimmed)
    _refresh()
    assert all(r.source_url != MID for r in corpus.search(q("exit load"), "hdfc_mid_cap"))


def _active_explainer(db, url, fact="exit_load"):
    bullet = Bullet("Exit load is 1% within 1 year.", url, 1)
    identifier = canonical.create(
        db, run_id=None, version=1, fact_type=fact, scheme_id="hdfc_mid_cap", topic=q("exit load"),
        bullets=[bullet],
    ).id
    canonical.approve(db, identifier)
    db.commit()
    return identifier


def _status(db, identifier):
    db.expire_all()
    return db.get(models.Explainer, identifier).status


def test_any_refresh_marks_explainers_of_a_changed_page_stale(corpus, db):
    """Passages get new ids when re-indexed, so an explainer of the old ones must not stay canonical."""
    changed = _active_explainer(db, MID)
    untouched = _active_explainer(db, KYC, fact="other")
    page = b"<html><body><h2>Exit load</h2><p>Exit load of 3% within 90 days.</p></body></html>"
    _refresh({MID: httpx.Response(200, content=page)})
    assert _status(db, changed) == "stale"
    assert _status(db, untouched) != "stale"


def test_explainers_of_a_page_taken_off_the_allowlist_are_stale(corpus, db, tmp_path, monkeypatch):
    identifier = _active_explainer(db, KYC)
    settings = get_settings()
    config = yaml.safe_load(settings.sources_config.read_text(encoding="utf-8"))
    config["sources"] = [entry for entry in config["sources"] if entry["url"] != KYC]
    trimmed = tmp_path / "sources.yaml"
    trimmed.write_text(yaml.safe_dump(config), encoding="utf-8")
    monkeypatch.setattr(settings, "sources_config", trimmed)
    _refresh()
    assert _status(db, identifier) == "stale"


def test_a_long_scheme_page_returns_up_to_twelve_chunks(corpus):
    # On real scheme pages the chunk holding the expense ratio figure ranked 10th to 12th, behind
    # general definitions, so a window of 8 hid it.
    sections = "".join(
        f"<h2>Topic {n}</h2><p>HDFC Mid Cap Fund detail {n}: expense ratio and exit load notes.</p>"
        for n in range(15)
    )
    html = f"<html><body><main><h1>HDFC Mid Cap Fund</h1>{sections}</main></body></html>"
    page = httpx.Response(200, content=html)
    assert _refresh({MID: page}).failed == []
    results = corpus.search(q("What is the expense ratio of HDFC Mid Cap Fund?"), "hdfc_mid_cap")
    assert len(results) == 12
