import re

from backend.sources.parse import Section


def _pieces(text: str, max_chars: int) -> list[str]:
    """Lines, then sentences, then words, then raw slices - whatever is needed to fit."""
    pieces: list[str] = []
    for line in text.split("\n"):
        units = [line] if len(line) <= max_chars else re.split(r"(?<=[.!?])\s+", line)
        for unit in units:
            while len(unit) > max_chars:
                cut = unit.rfind(" ", 0, max_chars + 1)
                cut = cut if cut > 0 else max_chars
                pieces.append(unit[:cut].strip())
                unit = unit[cut:].strip()
            if unit:
                pieces.append(unit)
    return pieces


def chunk(sections: list[Section], max_chars: int = 1200) -> list[Section]:
    chunks: list[Section] = []
    for section in sections:
        current = ""
        for piece in _pieces(section.text, max_chars):
            if current and len(current) + 1 + len(piece) > max_chars:
                chunks.append(Section(section.heading, current))
                current = ""
            current = f"{current}\n{piece}" if current else piece
        if current:
            chunks.append(Section(section.heading, current))
    return chunks
