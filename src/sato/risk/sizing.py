"""Position sizing — pure functions."""

from __future__ import annotations

import math

from sato.config import RiskConfig


def size_shares(
    *,
    equity: float,
    price: float,
    config: RiskConfig,
) -> tuple[float, float, list[str]]:
    """
    Return (qty, applied_notional, reason_notes).

    Caps by min(notional cap, pct of equity), floored to share precision.
    Fractional shares allowed for micro notionals.
    """
    notes: list[str] = []
    if price <= 0 or math.isnan(price):
        return 0.0, 0.0, ["invalid_price"]

    notional_from_pct = equity * config.max_position_pct
    applied = min(config.max_notional_per_trade_usd, notional_from_pct)
    if applied < config.max_notional_per_trade_usd:
        notes.append("position_pct_cap")
    else:
        notes.append("notional_cap")

    qty = applied / price
    # Round down to 4 decimal places (fractional share friendly)
    qty = math.floor(qty * 10_000) / 10_000
    if qty <= 0:
        return 0.0, 0.0, notes + ["zero_qty"]
    return qty, qty * price, notes
