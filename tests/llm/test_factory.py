import pytest
from pydantic import ValidationError

from backend import settings as settings_module
from backend.llm import build_client
from backend.llm.claude import ClaudeClient
from backend.llm.gemini import GeminiClient


@pytest.fixture
def use(monkeypatch):
    def choose(provider, **env):
        monkeypatch.setenv("LLM_PROVIDER", provider)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        settings_module.get_settings.cache_clear()

    yield choose
    settings_module.get_settings.cache_clear()


def test_anthropic_is_the_default(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    settings_module.get_settings.cache_clear()
    try:
        assert settings_module.get_settings().llm_provider == "anthropic"
    finally:
        settings_module.get_settings.cache_clear()


def test_gemini_is_chosen_by_the_setting(use):
    use("gemini", GEMINI_API_KEY="k")
    assert isinstance(build_client(), GeminiClient)


def test_anthropic_is_chosen_by_the_setting(use):
    use("anthropic", ANTHROPIC_API_KEY="k")
    assert isinstance(build_client(), ClaudeClient)


def test_an_unknown_provider_is_refused_at_startup(use):
    use("openai")
    with pytest.raises(ValidationError):
        settings_module.get_settings()


def test_the_model_name_follows_the_provider(use):
    use("gemini", GEMINI_MODEL="gemini-x")
    assert settings_module.get_settings().active_model == "gemini-x"
    use("anthropic", LLM_MODEL="claude-y")
    assert settings_module.get_settings().active_model == "claude-y"
