"""Fetch every allowlisted page and report whether the text we need is in it."""

from backend.sources.allowlist import load_allowlist
from backend.sources.chunk import chunk
from backend.sources.fetch import fetch
from backend.sources.parse import parse, strip_performance


def main() -> int:
    failed = 0
    for source in load_allowlist():
        try:
            chunks = chunk(strip_performance(parse(source, fetch(source))))
        except Exception as error:
            failed += 1
            print(f"FAILED {source.url}: {type(error).__name__}: {error}")
            continue
        text = " ".join(f"{c.heading} {c.text}" for c in chunks).lower()
        print(
            f"ok     {source.url}: {len(text)} chars, expense ratio: {'expense ratio' in text}, "
            f"exit load: {'exit load' in text}"
        )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
