import json

import httpx
import pytest
from pydantic import BaseModel

from backend.llm.client import LLMError, LLMRefusal, LLMTruncated
from backend.llm.gemini import GeminiClient
from backend.safety.pii import scrub


class Item(BaseModel):
    note: str


class Out(BaseModel):
    answer: str
    number: int
    items: list[Item] = []


OK = {"answer": "ok", "number": 1}


def reply(payload=None, finish="STOP", text=None, usage=(10, 5), parts=None):
    body = {
        "candidates": [
            {
                "finishReason": finish,
                "content": {
                    "parts": parts or [{"text": text if text is not None else json.dumps(payload or OK)}]
                },
            }
        ],
        "usageMetadata": {"promptTokenCount": usage[0], "candidatesTokenCount": usage[1]},
    }
    return httpx.Response(200, json=body)


def client_for(*responses, sleeps=None):
    """A client whose HTTP layer replays `responses` in order and records each request."""
    sent, queue = [], list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    http = httpx.Client(transport=httpx.MockTransport(handler))
    pauses = sleeps if sleeps is not None else []
    return GeminiClient(http=http, api_key="test-key", model="gemini-test", sleep=pauses.append), sent, pauses


def call(client, prompt=None, effort="low"):
    return client.complete(task="t", system="s", prompt=prompt or scrub("q").text, schema=Out, effort=effort)


def test_plain_str_prompt_raises_and_sends_nothing():
    client, sent, _ = client_for(reply())
    with pytest.raises(TypeError):
        call(client, prompt="plain")
    assert sent == []


def test_request_shape_keeps_the_key_out_of_the_url():
    client, sent, _ = client_for(reply())
    assert call(client) == Out(answer="ok", number=1)
    request = sent[0]
    assert request.url.path.endswith("/models/gemini-test:generateContent")
    assert "test-key" not in str(request.url)
    assert request.headers["x-goog-api-key"] == "test-key"
    body = json.loads(request.content)
    assert body["systemInstruction"] == {"parts": [{"text": "s"}]}
    assert body["contents"] == [{"role": "user", "parts": [{"text": "q"}]}]
    config = body["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert config["responseJsonSchema"]["properties"]["answer"]["type"] == "string"
    assert "temperature" not in config


@pytest.mark.parametrize("effort,level", [("low", "LOW"), ("medium", "MEDIUM")])
def test_effort_sets_the_thinking_level(effort, level):
    client, sent, _ = client_for(reply())
    call(client, effort=effort)
    assert json.loads(sent[0].content)["generationConfig"]["thinkingConfig"] == {"thinkingLevel": level}


def test_thinking_parts_are_not_part_of_the_answer():
    parts = [{"text": "let me think", "thought": True}, {"text": '{"answer": "ok", "number": 2}'}]
    client, _, _ = client_for(reply(parts=parts))
    assert call(client).number == 2


@pytest.mark.parametrize(
    "finish,error",
    [("SAFETY", LLMRefusal), ("PROHIBITED_CONTENT", LLMRefusal), ("MAX_TOKENS", LLMTruncated)],
)
def test_finish_reasons(finish, error):
    client, _, _ = client_for(reply(finish=finish, text='{"answer": "tru'))
    with pytest.raises(error):
        call(client)


def test_a_blocked_prompt_is_a_refusal():
    blocked = httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})
    client, _, _ = client_for(blocked)
    with pytest.raises(LLMRefusal):
        call(client)


def test_invalid_output_is_an_llm_error():
    client, _, _ = client_for(reply(payload={"answer": "ok"}))
    with pytest.raises(LLMError):
        call(client)


def test_string_fields_are_scrubbed():
    payload = {"answer": "PAN ABCDE1234F", "number": 3, "items": [{"note": "OTP 482913"}]}
    client, _, _ = client_for(reply(payload=payload))
    out = call(client)
    assert "ABCDE1234F" not in out.answer and "482913" not in out.items[0].note


def test_usage_is_totalled_under_the_same_names_as_claude():
    client, _, _ = client_for(reply(usage=(10, 5)))
    call(client)
    call(client)
    assert client.usage == {"input_tokens": 20, "output_tokens": 10}


def test_a_rate_limit_is_retried_after_waiting():
    limited = httpx.Response(429, headers={"retry-after": "7"}, json={"error": {"message": "quota"}})
    client, sent, pauses = client_for(limited, reply())
    assert call(client).number == 1
    assert len(sent) == 2 and pauses == [7.0]


def per_minute_limit(delay="35s"):
    details = [
        {
            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
            "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}],
        },
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay},
    ]
    return httpx.Response(429, json={"error": {"message": "quota", "details": details}})


def test_a_per_minute_limit_waits_as_long_as_google_says():
    client, sent, pauses = client_for(per_minute_limit("35s"), reply())
    assert call(client).number == 1
    assert len(sent) == 2 and pauses == [36.0]


def test_an_absurdly_long_wait_is_capped():
    client, _, pauses = client_for(per_minute_limit("900s"), reply())
    call(client)
    assert pauses == [90.0]


def test_a_server_error_is_retried_with_a_growing_pause():
    down = httpx.Response(503, json={"error": {"message": "overloaded"}})
    client, sent, pauses = client_for(down, down, reply())
    assert call(client).number == 1
    assert len(sent) == 3 and len(pauses) == 2 and pauses[1] > pauses[0]


def test_giving_up_names_the_status_but_never_the_key_or_the_prompt():
    down = httpx.Response(429, json={"error": {"message": "quota exceeded"}})
    client, sent, _ = client_for(down)
    with pytest.raises(LLMError) as raised:
        call(client, prompt=scrub("my question").text)
    message = str(raised.value)
    assert "429" in message and "test-key" not in message and "my question" not in message
    assert len(sent) == 4  # one try and three retries


def daily_quota_exhausted():
    details = [
        {
            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
            "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}],
        },
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "54000s"},
    ]
    error = {"message": "You exceeded your current quota", "details": details}
    return httpx.Response(429, json={"error": error})


def test_a_used_up_daily_quota_is_not_retried_and_says_when_it_resets():
    client, sent, pauses = client_for(daily_quota_exhausted())
    with pytest.raises(LLMError) as raised:
        call(client)
    assert len(sent) == 1 and pauses == []
    message = str(raised.value)
    assert "daily" in message and "gemini-test" in message and "15 hours" in message


def test_a_bad_request_is_not_retried_and_says_why():
    bad = httpx.Response(400, json={"error": {"message": "API key not valid", "status": "INVALID_ARGUMENT"}})
    client, sent, _ = client_for(bad)
    with pytest.raises(LLMError) as raised:
        call(client)
    assert len(sent) == 1
    assert "400" in str(raised.value) and "API key not valid" in str(raised.value)


def test_a_network_failure_is_an_llm_error():
    def boom(request):
        raise httpx.ConnectError("no route")

    http = httpx.Client(transport=httpx.MockTransport(boom))
    client = GeminiClient(http=http, api_key="k", model="m", sleep=lambda _: None)
    with pytest.raises(LLMError):
        call(client)


def test_no_key_is_an_llm_error_before_any_request():
    http = httpx.Client(transport=httpx.MockTransport(lambda r: reply()))
    client = GeminiClient(http=http, api_key="", model="m")  # "" = no key, even if .env has one
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        call(client)


@pytest.mark.live
def test_live_gemini_returns_the_schema():
    out = GeminiClient().complete(
        task="live", system="Answer with the schema.", prompt=scrub("What is two plus two?").text,
        schema=Out, effort="low",
    )
    assert out.number == 4
