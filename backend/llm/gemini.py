"""The Gemini client: the same contract as ClaudeClient, over Google's REST API.

It uses httpx directly (already a dependency) and keeps the key in a header, never in the URL, so it
cannot end up in a request log. Errors name the HTTP status and Google's own message, but never the
prompt or the key.
"""

import time
from collections.abc import Callable

import httpx
from pydantic import ValidationError

from backend.llm.client import Effort, LLMError, LLMRefusal, LLMTruncated, T, require_safe, scrub_model
from backend.safety.pii import SafeText
from backend.settings import get_settings

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
THINKING = {"low": "LOW", "medium": "MEDIUM"}
RETRIES = 3
MAX_PAUSE = 90.0
RETRYABLE = {429, 500, 502, 503, 504}
REFUSED = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}


def _api_message(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"]["message"])[:300]
    except (ValueError, KeyError, TypeError):
        return ""


def _daily_quota(response: httpx.Response, model: str) -> str | None:
    """Words for a used-up daily quota, or None. Waiting a few seconds cannot clear a daily limit."""
    try:
        details = response.json()["error"]["details"]
    except (ValueError, KeyError, TypeError):
        return None
    if not any(
        "PerDay" in str(violation.get("quotaId", ""))
        for detail in details
        for violation in detail.get("violations") or []
    ):
        return None
    hours = ""
    for detail in details:
        delay = str(detail.get("retryDelay", ""))
        if delay.endswith("s") and delay[:-1].replace(".", "", 1).isdigit():
            hours = f", resets in about {round(float(delay[:-1]) / 3600)} hours"
    return f"the daily free-tier quota for {model} is used up{hours}"


def _text(candidate: dict) -> str:
    parts = (candidate.get("content") or {}).get("parts") or []
    return "".join(part.get("text", "") for part in parts if not part.get("thought"))


class GeminiClient:
    def __init__(
        self,
        http: httpx.Client | None = None,
        api_key: str | None = None,
        model: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        settings = get_settings()
        if api_key is None and settings.gemini_api_key:
            api_key = settings.gemini_api_key.get_secret_value()
        self._key = api_key
        self._model = model or settings.gemini_model
        self._http = http or httpx.Client(timeout=180)
        self._sleep = sleep
        self.usage = {"input_tokens": 0, "output_tokens": 0}

    def _post(self, task: str, body: dict) -> dict:
        url = f"{BASE_URL}/models/{self._model}:generateContent"
        headers = {"x-goog-api-key": self._key or ""}
        for attempt in range(RETRIES + 1):
            try:
                response = self._http.post(url, json=body, headers=headers)
            except httpx.HTTPError:
                raise LLMError(f"{task}: model request failed (network error)") from None
            if response.status_code == 200:
                return response.json()
            if response.status_code == 429 and (daily := _daily_quota(response, self._model)):
                raise LLMError(f"{task}: model request failed (HTTP 429) {daily}")
            if response.status_code in RETRYABLE and attempt < RETRIES:
                self._sleep(self._pause(response, attempt))
                continue
            detail = _api_message(response)
            raise LLMError(f"{task}: model request failed (HTTP {response.status_code}) {detail}".strip())
        raise AssertionError("unreachable")  # pragma: no cover

    @staticmethod
    def _pause(response: httpx.Response, attempt: int) -> float:
        """How long to wait: what the server asked for (header, or the body's retry delay), else back off."""
        try:
            return min(float(response.headers["retry-after"]), MAX_PAUSE)
        except (KeyError, ValueError):
            pass
        try:
            for detail in response.json()["error"]["details"]:
                delay = str(detail.get("retryDelay", ""))
                if delay.endswith("s") and delay[:-1].replace(".", "", 1).isdigit():
                    return min(float(delay[:-1]) + 1, MAX_PAUSE)
        except (ValueError, KeyError, TypeError):
            pass
        return float(2 ** (attempt + 1))

    def complete(
        self, *, task: str, system: str, prompt: SafeText, schema: type[T], effort: Effort
    ) -> T:
        require_safe(prompt)
        if not self._key:
            raise LLMError(f"{task}: no model access. Set GEMINI_API_KEY")
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": str(prompt)}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema.model_json_schema(),
                "maxOutputTokens": 16000,
                "thinkingConfig": {"thinkingLevel": THINKING[effort]},
            },
        }
        data = self._post(task, body)
        usage = data.get("usageMetadata") or {}
        self.usage["input_tokens"] += usage.get("promptTokenCount", 0) or 0
        self.usage["output_tokens"] += usage.get("candidatesTokenCount", 0) or 0
        if (data.get("promptFeedback") or {}).get("blockReason"):
            raise LLMRefusal(f"{task}: the model declined")
        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMError(f"{task}: the model returned no answer")
        finish = candidates[0].get("finishReason")
        if finish in REFUSED:
            raise LLMRefusal(f"{task}: the model declined")
        if finish == "MAX_TOKENS":
            raise LLMTruncated(f"{task}: the reply was cut off")
        try:
            return scrub_model(schema.model_validate_json(_text(candidates[0])))
        except ValidationError:
            raise LLMError(f"{task}: the reply did not match the schema") from None
