"""Put the seed questions through the response loop (uses the real model)."""

import yaml

from backend.agents.pipeline import handle_question
from backend.llm import build_client
from backend.settings import CONFIG_DIR
from backend.sources.index import Index


def main() -> None:
    llm, index = build_client(), Index()
    for text in yaml.safe_load((CONFIG_DIR / "questions_seed.yaml").read_text(encoding="utf-8")):
        print(f"queued question {handle_question(text, llm, index)}")


if __name__ == "__main__":
    main()
