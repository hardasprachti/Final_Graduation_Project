import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from backend.llm.claude import ClaudeClient
from backend.llm.client import LLMError, LLMRefusal, LLMTruncated
from backend.llm.fake import FakeLLM
from backend.safety.pii import scrub


class Item(BaseModel):
    note: str


class Out(BaseModel):
    answer: str
    number: int
    items: list[Item] = []


def stub(stop_reason="end_turn", payload=None, content=None):
    sent = []

    def create(**kwargs):
        sent.append(kwargs)
        text = json.dumps(payload or {"answer": "ok", "number": 1})
        return SimpleNamespace(
            stop_reason=stop_reason,
            content=content or [SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=10, output_tokens=5),
        )

    sdk = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    return sdk, sent


def call(client, prompt=None):
    return client.complete(task="t", system="s", prompt=prompt or scrub("q").text, schema=Out, effort="low")


def test_plain_str_prompt_raises():
    sdk, sent = stub()
    with pytest.raises(TypeError):
        call(ClaudeClient(sdk), prompt="plain")
    assert sent == []


def test_request_shape():
    sdk, sent = stub()
    assert call(ClaudeClient(sdk)) == Out(answer="ok", number=1)
    request = sent[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["fallbacks"] == "default"
    assert request["betas"] == ["server-side-fallback-2026-07-01"]
    assert request["output_config"]["effort"] == "low"
    assert request["output_config"]["format"]["type"] == "json_schema"
    assert request["messages"] == [{"role": "user", "content": "q"}]
    assert "temperature" not in request and "thinking" not in request


@pytest.mark.parametrize("reason,error", [("refusal", LLMRefusal), ("max_tokens", LLMTruncated)])
def test_stop_reasons(reason, error):
    sdk, _ = stub(stop_reason=reason, content=[SimpleNamespace(type="text", text='{"answer": "tru')])
    with pytest.raises(error):
        call(ClaudeClient(sdk))


def test_invalid_output_is_an_llm_error():
    sdk, _ = stub(payload={"answer": "ok"})
    with pytest.raises(LLMError):
        call(ClaudeClient(sdk))


def test_string_fields_are_scrubbed():
    sdk, _ = stub(payload={"answer": "PAN ABCDE1234F", "number": 3, "items": [{"note": "OTP 482913"}]})
    out = call(ClaudeClient(sdk))
    assert "ABCDE1234F" not in out.answer and "482913" not in out.items[0].note
    assert out.number == 3


def test_text_after_a_fallback_block_is_used():
    content = [
        SimpleNamespace(type="text", text='{"answer": "partial'),
        SimpleNamespace(type="fallback"),
        SimpleNamespace(type="thinking", thinking=""),
        SimpleNamespace(type="text", text='{"answer": "ok", "number": 2}'),
    ]
    sdk, _ = stub(content=content)
    assert call(ClaudeClient(sdk)).number == 2


def test_usage_is_totalled():
    sdk, _ = stub()
    client = ClaudeClient(sdk)
    call(client)
    call(client)
    assert client.usage == {"input_tokens": 20, "output_tokens": 10}


def test_fake_llm_records_calls_and_replays_in_order():
    fake = FakeLLM({"t": [Out(answer="a", number=1), LLMError("down")]})
    assert call(fake).answer == "a"
    with pytest.raises(LLMError):
        call(fake)
    assert [c["task"] for c in fake.calls] == ["t", "t"]
    with pytest.raises(TypeError):
        call(fake, prompt="plain")


@pytest.mark.live
def test_live_model_returns_the_schema():
    out = ClaudeClient().complete(
        task="live", system="Answer with the schema.", prompt=scrub("What is two plus two?").text,
        schema=Out, effort="low",
    )
    assert out.number == 4
