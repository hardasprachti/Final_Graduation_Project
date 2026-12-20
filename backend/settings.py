from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    llm_provider: Literal["anthropic", "gemini"] = "anthropic"
    anthropic_api_key: SecretStr | None = None
    llm_model: str = "claude-opus-5-5"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.6-flash"
    database_url: str = "postgresql+psycopg://groww:groww@localhost:5432/groww"
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    google_refresh_token: SecretStr = SecretStr("")
    google_doc_id: str = ""
    pulse_recipient: str = ""
    app_password: SecretStr = SecretStr("")
    session_secret: SecretStr = SecretStr("")
    cron_token: SecretStr = SecretStr("")
    trust_proxy: bool = False  # set only where a proxy appends x-forwarded-for
    sources_config: Path = CONFIG_DIR / "sources.yaml"

    @property
    def active_model(self) -> str:
        return self.gemini_model if self.llm_provider == "gemini" else self.llm_model


class Limits(BaseModel):
    reply_max_sentences: int
    pulse_max_words: int
    explainer_max_bullets: int
    explainer_distinct_links: int
    themes_max: int
    top_themes: int
    quotes: int
    quote_max_words: int
    action_ideas: int
    review_window_days: int
    rag_max_rounds: int
    reviewer_max_revisions: int
    weekly_max_retries: int
    repeat_threshold: int
    repeat_window_days: int
    low_confidence_below: float
    similarity_min: float


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def get_limits() -> Limits:
    return Limits(**yaml.safe_load((CONFIG_DIR / "limits.yaml").read_text(encoding="utf-8")))
