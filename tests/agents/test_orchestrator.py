import pytest

from backend.agents.orchestrator import classify
from backend.llm.fake import FakeLLM
from backend.safety.pii import scrub
from backend.types import Classification, FactType, Intent


@pytest.fixture(autouse=True)
def _sources(test_sources):
    pass


def model_says(intent="factual_fund", scheme="hdfc_mid_cap", fact="exit_load", confidence=0.9):
    return FakeLLM(
        {"classify": Classification(intent=intent, scheme_id=scheme, fact_type=fact, confidence=confidence)}
    )


def test_pii_only_question_never_reaches_the_model():
    llm = FakeLLM()
    result = classify(scrub("my PAN is ABCDE1234F"), llm)
    assert result.intent == Intent.personal_data and llm.calls == []


def test_classification_comes_from_the_model():
    llm = model_says()
    result = classify(scrub("What is the exit load on HDFC Mid-cap?"), llm)
    assert (result.intent, result.scheme_id, result.fact_type) == (
        Intent.factual_fund, "hdfc_mid_cap", FactType.exit_load,
    )
    call = llm.calls[0]
    assert call["task"] == "classify" and call["effort"] == "low"
    assert "hdfc_small_cap: HDFC Small Cap Fund" in call["prompt"]


@pytest.mark.parametrize("text,intent", [
    ("Which fund is better: HDFC Mid-cap or Small-cap?", Intent.comparison),
    ("Should I invest in HDFC Mid-cap?", Intent.advice),
    ("What returns did HDFC Mid-cap give?", Intent.returns),
])
def test_rule_verdict_wins_over_the_model(text, intent):
    assert classify(scrub(text), model_says()).intent == intent


def test_unknown_scheme_id_becomes_none():
    assert classify(scrub("exit load?"), model_says(scheme="hdfc_flexi_cap")).scheme_id is None


@pytest.mark.parametrize("text", [
    "What is the expense ratio of HDFC Flexi Cap?",
    "exit load on HDFC ELSS tax saver",
    "exit load on the HDFC large cap fund",
])
def test_a_scheme_that_contradicts_the_named_fund_type_becomes_none(text):
    assert classify(scrub(text), model_says(scheme="hdfc_mid_cap")).scheme_id is None


def test_named_fund_type_that_matches_is_kept():
    assert classify(scrub("midcap exit load?"), model_says()).scheme_id == "hdfc_mid_cap"


@pytest.mark.parametrize("text", [
    "What is the exit load on SBI Small Cap Fund?",
    "expense ratio of Axis Midcap",
    "Nippon India small cap exit load",
    "What is the minimum SIP for Parag Parikh Flexi Cap?",
])
def test_another_fund_house_never_gets_an_hdfc_scheme(text):
    scheme = "hdfc_mid_cap" if "mid" in text.lower() else "hdfc_small_cap"
    assert classify(scrub(text), model_says(scheme=scheme)).scheme_id is None


@pytest.mark.parametrize("text", [
    "I pay from my SBI account, what is the exit load on the mid cap fund?",
    "I moved from Axis to HDFC Mid Cap, what is its exit load?",
])
def test_a_bank_name_or_a_named_hdfc_fund_keeps_the_scheme(text):
    assert classify(scrub(text), model_says()).scheme_id == "hdfc_mid_cap"
