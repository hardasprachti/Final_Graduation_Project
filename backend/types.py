from enum import StrEnum

from pydantic import BaseModel


class Intent(StrEnum):
    factual_fund = "factual_fund"
    process_kyc = "process_kyc"
    advice = "advice"
    comparison = "comparison"
    returns = "returns"
    out_of_scope = "out_of_scope"
    personal_data = "personal_data"


class FactType(StrEnum):
    expense_ratio = "expense_ratio"
    exit_load = "exit_load"
    min_sip = "min_sip"
    lock_in = "lock_in"
    benchmark = "benchmark"
    riskometer = "riskometer"
    kyc_steps = "kyc_steps"
    statement_download = "statement_download"
    other = "other"


# Facts that differ between funds: answering one without knowing the fund would be a guess.
SCHEME_FACT_TYPES = frozenset(
    {
        FactType.expense_ratio,
        FactType.exit_load,
        FactType.min_sip,
        FactType.lock_in,
        FactType.benchmark,
        FactType.riskometer,
    }
)


class Classification(BaseModel):
    intent: Intent
    scheme_id: str | None
    fact_type: FactType
    confidence: float
