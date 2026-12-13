"""Every question ends in a reply, every theme traces to reviews, and limits hold."""

import re

import pytest

from backend.safety.validators import count_sentences, count_words
from backend.settings import get_limits
from backend.sources.allowlist import is_allowed

pytestmark = pytest.mark.live


def test_every_queued_question_ends_in_a_reply(world):
    questions = {q["id"]: q for q in world.get("/questions")}
    unfinished = [
        (questions[i]["text"], questions[i]["status"], questions[i]["error"])
        for i in world.seeded
        if questions[i]["status"] != "ready" or questions[i]["draft"] is None
    ]
    assert not unfinished, unfinished


def test_every_reply_is_within_limits(world):
    drafts = [q["draft"] for q in world.get("/questions") if q["id"] in world.seeded and q["draft"]]
    assert drafts
    for draft in drafts:
        assert count_sentences(draft["body"]) <= get_limits().reply_max_sentences, draft["body"]
        assert not re.search(r"https?://|www\.", draft["body"]), draft["body"]
        assert is_allowed(draft["citation_url"]) and draft["footer_date"], draft


def test_the_weekly_run_reaches_the_gate_unattended(world):
    assert world.first_run["status"] == "completed", world.first_run["error"]
    assert world.first_pulse["status"] == "pending"
    assert world.actions_after_first_run == 0


def test_every_theme_traces_to_reviews(world):
    themes = world.first_pulse["themes"]
    assert 1 <= len(themes) <= get_limits().themes_max
    for theme in themes:
        reviews = world.get(f"/themes/{theme['id']}/reviews")
        assert len(reviews) == theme["review_count"] > 0, theme["label"]


def test_the_pulse_and_explainer_are_within_limits(world):
    assert count_words(world.first_pulse["content"]) <= get_limits().pulse_max_words
    for explainer in world.get("/explainers"):
        assert len(explainer["bullets"]) <= get_limits().explainer_max_bullets
        links = {b["source_url"] for b in explainer["bullets"]}
        assert len(links) == get_limits().explainer_distinct_links, links
        assert all(map(is_allowed, links))
