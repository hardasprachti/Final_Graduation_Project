"""PII gateway (architecture 5.1). The only module that constructs SafeText.

Default-deny: a 4-8 digit number survives only when it is clearly an amount, year,
percentage, duration or date. Longer digit runs are redacted unless they are a
properly comma-grouped amount.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass


class SafeText(str):
    """Text that has passed the gateway (or comes from an official source)."""


@dataclass(frozen=True)
class ScrubResult:
    text: SafeText
    findings: dict[str, int]  # type -> count, never values


_DIGIT_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "shunya": "0", "sunya": "0", "ek": "1", "do": "2",
    "teen": "3", "char": "4", "chaar": "4", "paanch": "5", "panch": "5", "chhe": "6", "che": "6",
    "chhah": "6", "saat": "7", "aath": "8", "aat": "8", "nau": "9",
}
_WORD = "|".join(sorted(_DIGIT_WORDS, key=len, reverse=True))
_DIGIT_WORD_RUN = re.compile(rf"\b(?:{_WORD})\b(?:[\s,.-]+(?:{_WORD})\b){{2,}}", re.I)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_UPI = re.compile(r"[\w.-]{2,}@[a-z]{2,}\b", re.I)
_PAN_JOINED = re.compile(r"(?<![a-z0-9])[a-z]{5}\d{4}[a-z](?![a-z0-9])", re.I)
_PAN_SPLIT = re.compile(r"(?<![a-z0-9])[a-z]{5}[ .-]?(?:\d[ .-]?){4}[a-z](?![a-z0-9])", re.I)

# Comma-grouped amounts first, so their groups are not re-read as separate runs.
# Commas join digits only when the groups are single digits ("4,8,2,9").
_NUMBER = re.compile(
    r"(?P<grouped>(?<![\d,])(?:\d{1,2}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+)(?![\d,]))"
    r"|(?P<commas>(?<!\d)\d(?:,[ ]?\d(?!\d)){3,})"
    r"|(?P<run>\+?\d(?:[ \t.\-]{0,2}\d)*)"
)
_DATE = re.compile(
    r"(?<!\d)(?:(?:19|20)\d\d-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
    r"|(?:0?[1-9]|[12]\d|3[01])[/.-](?:0?[1-9]|1[0-2])[/.-](?:19|20)\d\d"
    r"|(?:19|20)\d\d-\d\d)(?!\d)"
)

_CONTEXT = [
    ("AADHAAR", re.compile(r"\ba+d+h*a+r\b|\baadhaar\b|\baadhar\b|\buid\b", re.I)),
    ("ACCOUNT", re.compile(r"\baccount\b|\bacc?t?\b|\ba/c\b|\bfolio\b", re.I)),
    ("OTP", re.compile(r"\botp\b|\bcode\b|\bpin\b|\bpassword\b|\bverification\b|\bcvv\b", re.I)),
    ("PHONE", re.compile(r"\bphone\b|\bmobile\b|\bcall\b|\bcontact\b|\bwhatsapp\b", re.I)),
]
_CURRENCY_BEFORE = re.compile(r"(?:₹|\brs\.?|\binr)\s*$", re.I)
_AMOUNT_BEFORE = re.compile(
    r"(?:\bsip(?:\s+of)?|\binvest(?:ed|ing)?|\bamount(?:\s+of)?|\blumpsum(?:\s+of)?)\s*$", re.I
)
_AMOUNT_AFTER = re.compile(
    r"^\s*(?:/-|rupees?\b|rs\b|inr\b|lakhs?\b|crores?\b|cr\b|per\s+month\b|a\s+month\b|monthly\b|p\.?m\.?\b)",
    re.I,
)
_UNIT_AFTER = re.compile(
    r"^\s*(?:%|percent\b|days?\b|months?\b|years?\b|yrs?\b|reviews?\b|questions?\b|times\b)", re.I
)


def _digit_words_to_digits(text: str) -> str:
    def join(match: re.Match[str]) -> str:
        return "".join(_DIGIT_WORDS[w.lower()] for w in re.findall(r"[a-z]+", match.group(), re.I))

    return _DIGIT_WORD_RUN.sub(join, text)


def _context(text: str, start: int) -> str | None:
    """The PII keyword closest before the number, within the same sentence."""
    window = re.split(r"[.!?]\s", text[max(0, start - 32):start])[-1]
    best: tuple[int, str] | None = None
    for kind, pattern in _CONTEXT:
        for m in pattern.finditer(window):
            if best is None or m.end() > best[0]:
                best = (m.end(), kind)
    return best[1] if best else None


def _classify_number(text: str, match: re.Match[str]) -> str | None:
    raw = match.group()
    digits = re.sub(r"\D", "", raw)
    n = len(digits)
    if n < 4:
        return None
    if match.lastgroup == "grouped" and n <= 9:
        return None
    before, after = text[: match.start()], text[match.end():]
    context = _context(text, match.start())

    if n <= 8:
        if _CURRENCY_BEFORE.search(before):
            return None
        if context:
            return context
        if _AMOUNT_BEFORE.search(before) or _AMOUNT_AFTER.search(after) or _UNIT_AFTER.search(after):
            return None
        if n == 4 and raw.isdigit() and 1900 <= int(digits) <= 2099:
            return None
        return "NUMBER"

    if (raw.startswith("+") and n >= 10) or (n == 10 and digits[0] in "6789"):
        return "PHONE"
    if context == "PHONE" or (n == 12 and digits.startswith("91") and digits[2] in "6789" and raw[0] == "+"):
        return "PHONE"
    if context == "ACCOUNT":
        return "ACCOUNT"
    if n == 12 and (context == "AADHAAR" or digits[0] in "23456789"):
        return "AADHAAR"
    return context or "NUMBER"


def scrub(raw: str) -> ScrubResult:
    found: Counter[str] = Counter()
    text = unicodedata.normalize("NFKC", raw)
    text = _digit_words_to_digits(text)

    def redact(kind: str) -> str:
        found[kind] += 1
        return f"[REDACTED_{kind}]"

    text = _EMAIL.sub(lambda _: redact("EMAIL"), text)
    text = _UPI.sub(lambda _: redact("UPI"), text)
    text = _PAN_JOINED.sub(lambda _: redact("PAN"), text)

    def split_pan(m: re.Match[str]) -> str:
        # A spaced form is ambiguous ("about 2013 a"); require a PAN hint or capitals.
        hinted = re.search(r"\bpan\b", text[max(0, m.start() - 32):m.start()], re.I)
        capitals = m.group() == m.group().upper()
        return redact("PAN") if hinted or capitals else m.group()

    text = _PAN_SPLIT.sub(split_pan, text)

    dates = [m.span() for m in _DATE.finditer(text)]
    pieces: list[str] = []
    end = 0
    for match in _NUMBER.finditer(text):
        is_date = any(a <= match.start() and match.end() <= b for a, b in dates)
        if is_date and _context(text, match.start()) is None:
            continue
        kind = _classify_number(text, match)
        if kind:
            pieces += [text[end:match.start()], redact(kind)]
            end = match.end()
    pieces.append(text[end:])
    return ScrubResult(SafeText("".join(pieces)), dict(found))


_FILLER = frozenset(
    "a aadhaar aadhar account acc and at call check code contact email folio for got hello help here hi i "
    "id is it mail me mobile my no number of on otp pan phone pin please pls sir the this to upi what "
    "was with".split()
)


def is_pii_only(result: ScrubResult) -> bool:
    """True when nothing answerable remains once the redacted values are removed."""
    if not result.findings:
        return False
    rest = re.sub(r"\[REDACTED_[A-Z]+\]", " ", result.text)
    return all(word in _FILLER for word in re.findall(r"[a-z]+", rest.lower()))


def from_official_source(text: str) -> SafeText:
    """For backend/sources only: allowlisted official pages are not user data."""
    return SafeText(text)


def from_storage(text: str) -> SafeText:
    """For backend/db only: the column accepted SafeText, so its contents are safe."""
    return SafeText(text)


def _require(part: str) -> None:
    if not isinstance(part, SafeText):
        raise TypeError("expected SafeText; pass the value through scrub() first")


def join(parts: Iterable[SafeText], sep: str = "\n") -> SafeText:
    parts = list(parts)
    for part in parts:
        _require(part)
    return SafeText(sep.join(parts))


def tagged(tag: str, body: SafeText, **attrs: int | str) -> SafeText:
    """Wrap untrusted content so a prompt can say it is data. The body cannot close the tag."""
    _require(body)
    rendered = ""
    for name, value in attrs.items():
        if not re.fullmatch(r"[\w:.-]*", str(value)):
            raise TypeError(f"unsafe attribute value for {name}")
        rendered += f' {name}="{value}"'
    escaped = body.replace("<", "‹")
    return SafeText(f"<{tag}{rendered}>{escaped}</{tag}>")


def app_version(value: str) -> SafeText | None:
    """Dotted version numbers would otherwise read as long digit runs. Anything else is dropped."""
    value = value.strip()
    return SafeText(value) if re.fullmatch(r"\d{1,3}(?:\.\d{1,4}){1,2}", value) else None
