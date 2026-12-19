"""Fund house names in one place, so no rule has to name a single house."""

import re

HOUSES = (
    "hdfc", "sbi", "icici", "axis", "kotak", "nippon", "mirae", "aditya birla", "uti", "dsp", "tata",
    "franklin", "quant", "parag parikh", "ppfas", "motilal", "canara", "invesco", "sundaram", "edelweiss",
    "bandhan", "baroda", "pgim", "hsbc", "union", "mahindra", "lic", "navi", "whiteoak", "360 one", "samco",
    "helios", "quantum", "shriram", "zerodha", "jm financial", "bajaj finserv",
)

# A bank of the same name ("my SBI account", "HDFC bank") is not a fund.
_NOT_A_BANK = r"(?!\s+(?:bank|account|upi|net[\s-]?banking))"

ALTERNATION = "|".join(re.escape(name) for name in HOUSES)
KNOWN = re.compile(rf"\b(?:{ALTERNATION})\b{_NOT_A_BANK}", re.I)


def named(name: str) -> re.Pattern[str]:
    """Matches one fund house, by its first word, when a question names it as a fund house."""
    return re.compile(rf"\b{re.escape(name)}\b{_NOT_A_BANK}", re.I)
