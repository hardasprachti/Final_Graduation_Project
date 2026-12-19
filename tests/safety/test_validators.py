import pytest

from backend.safety.validators import count_sentences, count_words, find_banned_phrases


@pytest.mark.parametrize("text", [
    "You should invest; it will outperform.",
    "We recommend this fund.",
    "This is a good investment.",
    "It has delivered higher returns than its peers.",
    "Returns are guaranteed.",
    "It is better than the Small Cap fund.",
])
def test_banned(text):
    assert find_banned_phrases(text)


@pytest.mark.parametrize("text", [
    "The expense ratio is 0.8%.",
    "You should submit your PAN card to update KYC.",
    "The benchmark is the NIFTY Midcap 150 Total Returns Index.",
    "Capital gains statements can be downloaded for filing income tax returns.",
])
def test_not_banned(text):
    assert find_banned_phrases(text) == []


def test_count_sentences():
    assert count_sentences("The ratio is 1.5%. Rs. 500 is the minimum, e.g. for SIP.") == 2
    assert count_sentences("One! Two? Three") == 3
    assert count_sentences("") == 0
    assert count_sentences("HDFC Asset Management Co. Ltd. manages No. 1 schemes, i.e. these.") == 1


def test_count_words():
    assert count_words("Top 3 themes: KYC - onboarding (12 reviews).") == 7


@pytest.mark.parametrize("text", [
    "Recommending Motilal Oswal Midcap to everyone.",
    "I would recommend HDFC here.",
])
def test_recommending_any_fund_house_is_banned(text):
    assert find_banned_phrases(text)
