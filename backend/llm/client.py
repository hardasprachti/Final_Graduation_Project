from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel

from backend.safety.pii import SafeText, scrub

T = TypeVar("T", bound=BaseModel)
Effort = Literal["low", "medium"]


class LLMError(Exception):
    """A model call failed. Callers produce a fallback or a failed step, never an unchecked draft."""


class LLMRefusal(LLMError):
    pass


class LLMTruncated(LLMError):
    pass


class LLMClient(Protocol):
    def complete(
        self, *, task: str, system: str, prompt: SafeText, schema: type[T], effort: Effort
    ) -> T: ...


def require_safe(prompt: SafeText) -> None:
    if not isinstance(prompt, SafeText):
        raise TypeError("model prompts must be SafeText")


def _clean(value):
    if isinstance(value, str):
        return str(scrub(value).text)
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


def scrub_model[M: BaseModel](result: M) -> M:
    """Model output is untrusted text: every string goes back through the gateway."""
    return type(result).model_validate(_clean(result.model_dump()))
