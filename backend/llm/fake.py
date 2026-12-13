"""Scripted LLMClient for tests and evals."""

from pydantic import BaseModel

from backend.llm.client import Effort, T, require_safe
from backend.safety.pii import SafeText


class FakeLLM:
    def __init__(self, responses: dict[str, object] | None = None):
        """responses: task -> model, exception, or a list consumed in order."""
        self.responses = {
            task: list(value) if isinstance(value, list) else value
            for task, value in (responses or {}).items()
        }
        self.calls: list[dict] = []

    def complete(
        self, *, task: str, system: str, prompt: SafeText, schema: type[T], effort: Effort
    ) -> T:
        require_safe(prompt)
        self.calls.append(
            {"task": task, "system": system, "prompt": prompt, "schema": schema, "effort": effort}
        )
        if task not in self.responses:
            raise AssertionError(f"unexpected model task: {task}")
        value = self.responses[task]
        if isinstance(value, list):
            if not value:
                raise AssertionError(f"no response left for model task: {task}")
            value = value.pop(0)
        if callable(value) and not isinstance(value, (BaseModel, type)):
            value = value(prompt)
        if isinstance(value, BaseException):
            raise value
        return schema.model_validate(value.model_dump())
