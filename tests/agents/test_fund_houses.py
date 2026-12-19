"""Two fund houses in one allowlist: a question is only ever answered with the fund it names."""

import pytest

from backend.agents.orchestrator import classify
from backend.llm.fake import FakeLLM
from backend.safety.pii import scrub
from backend.sources.allowlist import scheme_houses
from backend.types import Classification
from tests.conftest import FIXTURES


@pytest.fixture(autouse=True)
def _two_houses(monkeypatch):
    from backend.settings import get_settings

    monkeypatch.setattr(get_settings(), "sources_config", FIXTURES / "sources_two_houses.yaml")


def model_says(scheme):
    answer = Classification(intent="factual_fund", scheme_id=scheme, fact_type="exit_load", confidence=0.9)
    return FakeLLM({"classify": answer})


def scheme_for(text, scheme):
    return classify(scrub(text), model_says(scheme)).scheme_id


def test_the_fund_house_is_taken_from_the_config_or_the_first_word_of_the_title():
    assert scheme_houses() == {
        "hdfc_mid_cap": "hdfc",
        "hdfc_small_cap": "hdfc",
        "motilal_midcap": "motilal",
    }


@pytest.mark.parametrize("text", [
    "What is the exit load of Motilal Oswal Midcap Fund?",
    "motilal midcap exit load?",
    "I pay from my HDFC bank account, what is the exit load on Motilal Oswal Midcap?",
])
def test_a_named_fund_house_keeps_its_own_scheme(text):
    assert scheme_for(text, "motilal_midcap") == "motilal_midcap"


@pytest.mark.parametrize("text,wrong", [
    ("What is the exit load of Motilal Oswal Midcap Fund?", "hdfc_mid_cap"),
    ("exit load of HDFC Mid Cap Fund?", "motilal_midcap"),
    ("exit load of SBI mid cap fund?", "motilal_midcap"),
    ("exit load of SBI mid cap fund?", "hdfc_mid_cap"),
])
def test_a_scheme_of_a_different_house_than_the_one_named_becomes_none(text, wrong):
    assert scheme_for(text, wrong) is None


def test_no_house_named_and_two_houses_offer_the_fund_type_asks_which_fund():
    assert scheme_for("midcap exit load?", "hdfc_mid_cap") is None
    assert scheme_for("midcap exit load?", "motilal_midcap") is None


def test_no_house_named_but_only_one_house_offers_the_fund_type_keeps_it():
    assert scheme_for("small cap exit load?", "hdfc_small_cap") == "hdfc_small_cap"
