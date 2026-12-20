from pathlib import Path

import httpx
import pytest
import respx

from backend.settings import CONFIG_DIR
from backend.sources.allowlist import Source, educational_url, is_allowed, load_allowlist
from backend.sources.chunk import chunk
from backend.sources.fetch import NotAllowed, fetch
from backend.sources.parse import Section, parse, strip_performance

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
MID = "https://amc.example.org/hdfc-mid-cap"


@pytest.fixture(autouse=True)
def _sources(test_sources):
    pass


def mid_source():
    return next(s for s in load_allowlist(FIXTURES / "sources.yaml") if s.url == MID)


def sections():
    return parse(mid_source(), (FIXTURES / "mid_cap.html").read_bytes())


def test_shipped_config_loads_and_lists_the_educational_page():
    sources = load_allowlist(CONFIG_DIR / "sources.yaml")
    assert "https://investor.sebi.gov.in/" in [s.url for s in sources]
    assert educational_url(CONFIG_DIR / "sources.yaml") == "https://investor.sebi.gov.in/"


def test_is_allowed_is_an_exact_match():
    assert is_allowed(MID)
    assert not is_allowed("https://amc.example.org/other")
    assert not is_allowed(MID + "?x=1")


@respx.mock
def test_fetch_returns_bytes():
    respx.get(MID).mock(return_value=httpx.Response(200, content=b"page"))
    assert fetch(mid_source()) == b"page"


def test_fetch_refuses_an_unlisted_url():
    source = Source("https://blog.example.com/x", "t", "p", None, "html")
    with pytest.raises(NotAllowed):
        fetch(source)


@respx.mock
def test_fetch_refuses_a_redirect_off_the_allowlist():
    respx.get(MID).mock(return_value=httpx.Response(302, headers={"location": "https://blog.example.com/x"}))
    blog = respx.get("https://blog.example.com/x").mock(return_value=httpx.Response(200))
    with pytest.raises(NotAllowed):
        fetch(mid_source())
    assert not blog.called


@respx.mock
def test_fetch_raises_on_http_error():
    respx.get(MID).mock(return_value=httpx.Response(500))
    with pytest.raises(httpx.HTTPStatusError):
        fetch(mid_source())


@respx.mock
def test_fetch_tries_again_after_a_dropped_connection(monkeypatch):
    pauses = []
    monkeypatch.setattr("backend.sources.fetch.time.sleep", pauses.append)
    dropped = [httpx.ConnectError("reset"), httpx.ReadTimeout("slow")]
    route = respx.get(MID).mock(side_effect=[*dropped, httpx.Response(200, content=b"page")])
    assert fetch(mid_source()) == b"page"
    assert route.call_count == 3 and len(pauses) == 2


@respx.mock
def test_fetch_gives_up_after_three_dropped_connections(monkeypatch):
    monkeypatch.setattr("backend.sources.fetch.time.sleep", lambda _: None)
    route = respx.get(MID).mock(side_effect=httpx.ConnectError("reset"))
    with pytest.raises(httpx.ConnectError):
        fetch(mid_source())
    assert route.call_count == 3


@respx.mock
def test_fetch_does_not_retry_a_page_that_answered_with_an_error(monkeypatch):
    monkeypatch.setattr("backend.sources.fetch.time.sleep", lambda _: None)
    route = respx.get(MID).mock(return_value=httpx.Response(404))
    with pytest.raises(httpx.HTTPStatusError):
        fetch(mid_source())
    assert route.call_count == 1


def test_parse_keeps_headings_and_drops_page_chrome():
    parsed = sections()
    text = " ".join(s.text for s in parsed)
    assert any(s.heading.endswith("Exit load") and "1% if units" in s.text for s in parsed)
    assert "ignore me" not in text and "Home" not in text and "Copyright" not in text


def test_strip_performance():
    kept = strip_performance(sections())
    text = " ".join(f"{s.heading} {s.text}" for s in kept)
    for gone in ("18.2%", "21.4%", "24%", "30.1", "Monthly figures", "Chart of growth", "Other fund A"):
        assert gone not in text
    for stays in ("expense ratio of the direct plan is 0.75%", "NIFTY Midcap 150", "₹100", "Exit load of 1%"):
        assert stays in text


def test_rows_of_percentages_are_removed():
    out = strip_performance([Section("Scheme", "Expense ratio 0.75%\nFund 12.1% 14.3% 16.9%")])
    assert out[0].text == "Expense ratio 0.75%"


def test_chunks_are_bounded_and_keep_their_heading():
    long = Section("Long", "\n".join(["word " * 60] * 10) + "\n" + "x" * 3000)
    chunks = chunk([long, Section("Short", "tiny")])
    assert all(len(c.text) <= 1200 for c in chunks)
    assert {c.heading for c in chunks} == {"Long", "Short"}
    assert sum(c.text.count("word") for c in chunks) == 600


def test_a_return_split_over_separate_lines_is_removed():
    # As laid out in a scheme page header: each figure and its label on its own line.
    header = (
        "Fund\n+13.36 %\n3Y annualised\n+0.65 %\n1D\nNAV: 18 Dec '26\n₹235.82\n"
        "Min. for SIP\n₹100\nExpense ratio\n0.73 %"
    )
    text = " ".join(s.text for s in strip_performance([Section("", header)]))
    for gone in ("13.36", "0.65", "annualised", "1D"):
        assert gone not in text
    for stays in ("₹235.82", "₹100", "0.73 %"):
        assert stays in text
