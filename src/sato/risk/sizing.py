"""Position sizing — vol-targeted with hard notional ceiling."""

from __future__ import annotations

import math

from sato.config import RiskConfig


def size_shares(
    *,
    equity: float,
    price: float,
    config: RiskConfig,
    atr: float | None = None,
    atr_pct: float | None = None,
) -> tuple[float, float, list[str]]:
    """
    Return (qty, applied_notional, reason_notes).

    Prefer volatility targeting when ATR is available:
      risk_dollars = equity * risk_per_trade_pct
      qty ≈ risk_dollars / atr
    Hard ceiling remains min(max_notional, equity * max_position_pct).
    """
    notes: list[str] = []
    if price <= 0 or math.isnan(price):
        return 0.0, 0.0, ["invalid_price"]

    notional_from_pct = equity * config.max_position_pct
    hard_cap = min(config.max_notional_per_trade_usd, notional_from_pct)

    atr_val = atr
    if atr_val is None and atr_pct is not None and price > 0:
        atr_val = atr_pct * price

    if atr_val is not None and atr_val > 1e-9 and config.risk_per_trade_pct > 0:
        risk_dollars = equity * config.risk_per_trade_pct
        vol_qty = risk_dollars / atr_val
        vol_notional = vol_qty * price
        applied = min(hard_cap, vol_notional)
        notes.append("vol_target")
        if applied < hard_cap - 1e-9:
            notes.append("vol_below_cap")
        else:
            notes.append("notional_cap" if hard_cap == config.max_notional_per_trade_usd else "position_pct_cap")
    else:
        applied = hard_cap
        if applied < config.max_notional_per_trade_usd:
            notes.append("position_pct_cap")
        else:
            notes.append("notional_cap")

    qty = applied / price
    qty = math.floor(qty * 10_000) / 10_000
    if qty <= 0:
        return 0.0, 0.0, notes + ["zero_qty"]
    return qty, qty * price, notes
