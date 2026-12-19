import io
import re
from dataclasses import dataclass

from pypdf import PdfReader
from selectolax.lexbor import LexborHTMLParser, LexborNode

from backend.sources.allowlist import Source


@dataclass(frozen=True)
class Section:
    heading: str
    text: str


_DROP = ["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg", "button"]
_HEADINGS = {f"h{i}": i for i in range(1, 7)}
_BLOCKS = {"p", "li", "div", "tr", "dt", "dd", "section", "article", "br", "ul", "ol"}


def _clean(text: str) -> str:
    return "\n".join(line for raw in text.split("\n") if (line := " ".join(raw.split())))


class _Builder:
    def __init__(self) -> None:
        self.sections: list[Section] = []
        self.path: list[tuple[int, str]] = []
        self.buffer: list[str] = []

    def heading(self) -> str:
        return " > ".join(title for _, title in self.path)

    def flush(self) -> None:
        text = _clean("".join(self.buffer))
        if text:
            self.sections.append(Section(self.heading(), text))
        self.buffer = []

    def open(self, level: int, title: str) -> None:
        self.flush()
        self.path = [(lv, t) for lv, t in self.path if lv < level] + [(level, title)]

    def walk(self, node: LexborNode) -> None:
        for child in node.iter(include_text=True):
            tag = child.tag
            if tag == "-text":
                self.buffer.append(child.text(deep=False))
            elif tag in _HEADINGS:
                self.open(_HEADINGS[tag], " ".join(child.text().split()))
            elif tag == "table":
                self.flush()
                rows = [
                    " | ".join(" ".join(c.text().split()) for c in row.css("th, td"))
                    for row in child.css("tr")
                ]
                self.buffer.append("\n".join(rows))
                self.flush()  # a table is its own section, so it can be dropped alone
            else:
                self.walk(child)
                if tag in _BLOCKS:
                    self.buffer.append("\n")
                else:
                    self.buffer.append(" ")


def _parse_html(raw: bytes) -> list[Section]:
    tree = LexborHTMLParser(raw)
    tree.strip_tags(_DROP)
    builder = _Builder()
    if tree.body:
        builder.walk(tree.body)
    builder.flush()
    return builder.sections


def _is_pdf_heading(line: str) -> bool:
    return (
        len(line) <= 60
        and not line.endswith((".", ",", ":", "%"))
        and not re.search(r"\d", line)
        and (line.isupper() or line.istitle())
    )


def _parse_pdf(raw: bytes) -> list[Section]:
    builder = _Builder()
    for page in PdfReader(io.BytesIO(raw)).pages:
        for line in (page.extract_text() or "").split("\n"):
            line = " ".join(line.split())
            if line and _is_pdf_heading(line):
                builder.open(1, line)
            else:
                builder.buffer.append(line + "\n")
    builder.flush()
    return builder.sections


def parse(source: Source, raw: bytes) -> list[Section]:
    return _parse_pdf(raw) if source.kind == "pdf" else _parse_html(raw)


_TAX = re.compile(r"\b(?:income[\s-]?tax|tax|total) returns?\b", re.I)
_PERFORMANCE_HEADING = re.compile(
    r"\breturns?\b|\bperformance\b|\bcagr\b|\bcalculator\b|\bcompar\w+|\bpeers?\b"
    r"|\bsimilar funds\b|\brank",
    re.I,
)
_PERCENT = re.compile(r"-?\d+(?:\.\d+)?\s*%")
_RETURN_WORD = re.compile(r"\breturns?\b|\bcagr\b|\bxirr\b|\bannuali[sz]ed\b", re.I)
_PERIOD = r"\b(?:1|3|5|10)\s*(?:y|yr|year)s?\b"
_PERIOD_HEADER = re.compile(rf"{_PERIOD}.*\|.*{_PERIOD}", re.I)


def _is_performance_line(line: str) -> bool:
    percents = len(_PERCENT.findall(line))
    return percents >= 3 or (percents >= 1 and bool(_RETURN_WORD.search(_TAX.sub(" ", line))))


_LONE_PERCENT = re.compile(r"^[+-]?\d+(?:\.\d+)?\s*%$")
_RETURN_LABEL = re.compile(r"^(?:\d+\s*[ym]\s+)?annuali[sz]ed$|^1\s*d$", re.I)


def _drop_split_returns(lines: list[str]) -> list[str]:
    """Some pages put a return and its label ("+13.4 %", "3Y annualised") on separate lines."""
    kept: list[str] = []
    for line in lines:
        if _RETURN_LABEL.match(line.strip()):
            if kept and _LONE_PERCENT.match(kept[-1].strip()):
                kept.pop()
            continue
        kept.append(line)
    return kept


def _is_return_table(text: str) -> bool:
    if "|" not in text:
        return False
    plain = _TAX.sub(" ", text)
    return bool(_PERIOD_HEADER.search(plain) or (_RETURN_WORD.search(plain) and _PERCENT.search(plain)))


def strip_performance(sections: list[Section]) -> list[Section]:
    """Remove performance data so comparisons are not available to retrieve (invariant I2)."""
    kept: list[Section] = []
    for section in sections:
        if _PERFORMANCE_HEADING.search(_TAX.sub(" ", section.heading)) or _is_return_table(section.text):
            continue
        lines = _drop_split_returns(section.text.split("\n"))
        text = "\n".join(line for line in lines if not _is_performance_line(line))
        if text:
            kept.append(Section(section.heading, text))
    return kept
