"""Writes the evaluation summary: pass counts, the sampled claims to check by eye, and token use."""

import datetime as dt
from collections import defaultdict
from pathlib import Path

from backend.settings import get_settings


def _cell(value: str) -> str:
    return " ".join(value.split()).replace("|", "\\|")


def write(path: Path, results: dict[str, str], findings) -> None:
    suites: dict[str, list[str]] = defaultdict(list)
    for nodeid, outcome in results.items():
        suites[nodeid.split("::")[0].removeprefix("evals/test_").removesuffix(".py")].append(outcome)
    lines = [
        "# Evaluation results",
        "",
        f"- Run at: {dt.datetime.now(dt.UTC):%Y-%m-%d %H:%M} UTC",
        f"- Model: {get_settings().active_model}",
        f"- Sources: {findings.corpus}",
        f"- Tokens: {findings.recorder.usage['input_tokens']:,} input, "
        f"{findings.recorder.usage['output_tokens']:,} output, "
        f"{len(findings.recorder.requests)} model requests",
        "",
        "| Suite | Passed | Total |",
        "|---|---|---|",
    ]
    lines += [f"| {name} | {o.count('passed')} | {len(o)} |" for name, o in sorted(suites.items())]
    failed = [nodeid for nodeid, outcome in results.items() if outcome != "passed"]
    if failed:
        lines += ["", "## Not passing", "", *(f"- {nodeid}" for nodeid in failed)]
    lines += [
        "",
        "## Sampled claims (check each by eye: does the passage say it?)",
        "",
        "| Claim | Source | Passage | Checks |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {_cell(c['claim'])} | {c['url']} | {_cell(c['passage'])} | {_cell(c['verdict'])} |"
        for c in findings.claims
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
