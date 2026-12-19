import pytest

from backend.safety.pii import scrub
from backend.safety.scope import ScopeVerdict, check_request


def s(text):
    return scrub(text).text


@pytest.mark.parametrize("text,verdict", [
    ("Should I invest in this fund?", ScopeVerdict.ADVICE),
    ("Is HDFC Mid-cap good for me?", ScopeVerdict.ADVICE),
    ("How much of my portfolio should be in small cap?", ScopeVerdict.ADVICE),
    ("Can you recommend a fund", ScopeVerdict.ADVICE),
    ("Which fund is better: HDFC Mid-cap or Small-cap?", ScopeVerdict.COMPARISON),
    ("HDFC large cap vs mid cap", ScopeVerdict.COMPARISON),
    ("What will 5000 a month become in 10 years?", ScopeVerdict.RETURNS),
    ("What returns did HDFC Small Cap give?", ScopeVerdict.RETURNS),
    ("Calculate my maturity value", ScopeVerdict.RETURNS),
    ("What is the exit load on HDFC Mid-cap?", ScopeVerdict.ALLOW),
    ("How should I update my KYC?", ScopeVerdict.ALLOW),
    ("What is the minimum SIP?", ScopeVerdict.ALLOW),
    ("How do I download my capital gains statement for tax returns?", ScopeVerdict.ALLOW),
    ("What is the benchmark of HDFC Large Cap?", ScopeVerdict.ALLOW),
])
def test_check_request(text, verdict):
    assert check_request(s(text)) == verdict


@pytest.mark.parametrize("text", [
    "Compare Motilal Oswal and Axis",
    "Compare HDFC and Motilal Oswal",
    "compare Motilal Oswal midcap and HDFC mid cap",
])
def test_comparing_fund_houses_is_refused(text):
    assert check_request(s(text)) == ScopeVerdict.COMPARISON
