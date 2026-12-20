from backend.llm.client import LLMClient
from backend.settings import get_settings


def build_client() -> LLMClient:
    """The model client the settings ask for. Only this package knows which providers exist."""
    if get_settings().llm_provider == "gemini":
        from backend.llm.gemini import GeminiClient

        return GeminiClient()
    from backend.llm.claude import ClaudeClient

    return ClaudeClient()
