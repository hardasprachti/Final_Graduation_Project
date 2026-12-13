import anthropic
from pydantic import ValidationError

from backend.llm.client import Effort, LLMError, LLMRefusal, LLMTruncated, T, require_safe, scrub_model
from backend.safety.pii import SafeText
from backend.settings import get_settings

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _final_text(content: list) -> str:
    """Text after the last fallback block: earlier text belongs to the model that declined."""
    parts: list[str] = []
    for block in content:
        if block.type == "fallback":
            parts = []
        elif block.type == "text":
            parts.append(block.text)
    return "".join(parts)


class ClaudeClient:
    def __init__(self, sdk: anthropic.Anthropic | None = None):
        if sdk is None:
            key = get_settings().anthropic_api_key
            sdk = anthropic.Anthropic(api_key=key.get_secret_value() if key else None)
        self._sdk = sdk
        self.usage = {"input_tokens": 0, "output_tokens": 0}

    def complete(
        self, *, task: str, system: str, prompt: SafeText, schema: type[T], effort: Effort
    ) -> T:
        require_safe(prompt)
        try:
            response = self._sdk.beta.messages.create(
                model=get_settings().llm_model,
                max_tokens=16000,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                output_config={
                    "effort": effort,
                    "format": {"type": "json_schema", "schema": anthropic.transform_schema(schema)},
                },
                system=system,
                messages=[{"role": "user", "content": str(prompt)}],
            )
        except (anthropic.AnthropicError, TypeError) as error:
            # TypeError is what the SDK raises when no credential can be resolved.
            raise LLMError(f"{task}: model request failed ({type(error).__name__})") from None
        for key in self.usage:
            self.usage[key] += getattr(response.usage, key, 0) or 0
        if response.stop_reason == "refusal":
            raise LLMRefusal(f"{task}: the model declined")
        if response.stop_reason == "max_tokens":
            raise LLMTruncated(f"{task}: the reply was cut off")
        try:
            result = schema.model_validate_json(_final_text(response.content))
            return scrub_model(result)
        except ValidationError:
            raise LLMError(f"{task}: the reply did not match the schema") from None
