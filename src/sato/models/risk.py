"""Risk decision models — output of the deterministic risk gate."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class RiskReasonCode(str, Enum):
    APPROVED = "approved"
    NOTIONAL_CAP = "notional_cap"
    POSITION_PCT_CAP = "position_pct_cap"
    MAX_OPEN_POSITIONS = "max_open_positions"
    GROSS_EXPOSURE = "gross_exposure"
    DAILY_LOSS_USD = "daily_loss_usd"
    DAILY_LOSS_PCT = "daily_loss_pct"
    CIRCUIT_OPEN = "circuit_open"
    DAY_TRADE_LIMIT = "day_trade_limit"
    NON_TRADABLE = "non_tradable"
    INVALID_SIDE = "invalid_side"
    ZERO_QTY = "zero_qty"
    INSUFFICIENT_SHARES = "insufficient_shares"
    INSUFFICIENT_BUYING_POWER = "insufficient_buying_power"
    UNKNOWN_PRICE = "unknown_price"
    BELOW_MIN_CONFIDENCE = "below_min_confidence"
    NAME_CONCENTRATION = "name_concentration"
    CORRELATION_HAIRCUT = "correlation_haircut"
    BUDGET_SKIPPED = "budget_skipped"


class RiskDecision(BaseModel):
    signal_id: str
    symbol: str
    side: str
    approved: bool
    reason_codes: list[RiskReasonCode] = Field(default_factory=list)
    sized_qty: float = 0.0
    max_notional: float = 0.0
    limit_price: float | None = None
    notes: str = ""
