from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

from backend.safety.pii import SafeText, from_official_source
from backend.settings import get_settings


@dataclass(frozen=True)
class Source:
    url: str
    title: str
    publisher: str
    scheme_id: str | None
    kind: Literal["html", "pdf"]
    fund_house: str | None = None  # e.g. "Motilal Oswal"; else the first word of the title


def _read(path: Path | None) -> dict:
    path = path or get_settings().sources_config
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def load_allowlist(path: Path | None = None) -> list[Source]:
    data = _read(path)
    sources = [Source(**entry) for entry in data.get("sources") or []]
    for source in sources:
        if not source.url.startswith("https://") or source.kind not in ("html", "pdf"):
            raise ValueError(f"bad source entry: {source.url}")
    if data["educational_url"] not in {s.url for s in sources}:
        raise ValueError("educational_url must also be listed under sources")
    return sources


def educational_url(path: Path | None = None) -> str:
    return _read(path)["educational_url"]


def is_allowed(url: str) -> bool:
    return any(source.url == url for source in load_allowlist())


def scheme_names() -> dict[str, str]:
    """scheme_id -> the title of its first page."""
    names: dict[str, str] = {}
    for source in load_allowlist():
        if source.scheme_id:
            names.setdefault(source.scheme_id, source.title)
    return names


def scheme_houses() -> dict[str, str]:
    """scheme_id -> the fund house's first word, lower case (the word a question would use)."""
    houses: dict[str, str] = {}
    for source in load_allowlist():
        if source.scheme_id:
            houses.setdefault(source.scheme_id, (source.fund_house or source.title).split()[0].lower())
    return houses


def scheme_catalog() -> SafeText:
    """For prompts. Config is owner-written, not user data."""
    return from_official_source("\n".join(f"{sid}: {name}" for sid, name in scheme_names().items()))
