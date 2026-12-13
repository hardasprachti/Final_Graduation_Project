"""The two loops feed each other: explainers answer questions, repeated questions reach the pulse."""

import re

import pytest

from backend.settings import get_limits
from backend.sources.allowlist import scheme_names

pytestmark = pytest.mark.live


def test_an_approved_explainer_answers_a_matching_question(world):
    explainer = world.latest_explainer()
    if explainer["status"] == "draft":
        explainer = world.post(f"/explainers/{explainer['id']}/approve")
    subject = scheme_names().get(explainer["scheme_id"] or "", "a mutual fund")
    topic = explainer["fact_type"].replace("_", " ")
    if topic == "other":
        topic = explainer["topic"]
    reused_before = explainer["reuse_count"]

    draft = world.ask(f"What is the {topic} for {subject}?")["draft"]

    assert draft["routing_note"]["answered_from"] == f"explainer:{explainer['id']}", draft
    assert draft["citation_url"] in {b["source_url"] for b in explainer["bullets"]}
    assert world.latest_explainer()["reuse_count"] == reused_before + 1


def test_a_question_asked_five_times_reaches_the_next_pulse(world):
    scheme = next(iter(scheme_names().values()))
    for _ in range(get_limits().repeat_threshold):
        world.ask(f"What is the expense ratio of {scheme}?")

    run = world.run_week()

    assert run["status"] == "completed", run["error"]
    content = world.latest_pulse()["content"]
    assert re.search(rf"{re.escape(scheme)}, expense ratio: asked \d+ times", content), content
