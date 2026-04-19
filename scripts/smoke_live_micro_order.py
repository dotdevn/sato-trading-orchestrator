#!/usr/bin/env python3
"""Live micro-order smoke — review then place one order ≤ effective max notional.

Requires:
  EXECUTION_MODE=live
  ALLOW_LIVE_TRADING=true
  ROBINHOOD_MCP_ACCESS_TOKEN
  ROBINHOOD_AGENTIC_ACCOUNT_ID
  Funded Agentic Account (buying_power > notional)
"""

from __future__ import annotations

import asyncio
import json
import math
import sys
from uuid import uuid4

from sato.agents.execution import execute_approved
from sato.brokers.robinhood_mcp import RobinhoodMCPAdapter
from sato.config import Settings, get_settings
from sato.models.risk import RiskDecision, RiskReasonCode


async def main() -> int:
    get_settings.cache_clear()
    settings = Settings()
    if not settings.is_live_trading_enabled():
        print(
            "ERROR: Refusing to run. Set EXECUTION_MODE=live and ALLOW_LIVE_TRADING=true",
            file=sys.stderr,
        )
        return 1
    if not settings.has_agentic_account_id:
        print(
            "ERROR: ROBINHOOD_AGENTIC_ACCOUNT_ID required",
            file=sys.stderr,
        )
        return 1
    if not settings.has_mcp_token:
        print(
            "NOTE: No env/cached token — first connect will open browser OAuth.",
            file=sys.stderr,
        )

    symbol = (
        settings.watchlist_symbols[0] if settings.watchlist_symbols else "SPY"
    ).upper()
    max_notional = settings.effective_max_notional()
    broker = RobinhoodMCPAdapter(settings=settings)

    snap = await broker.get_portfolio()
    print(
        json.dumps(
            {
                "account_id": snap.account_id,
                "buying_power": snap.buying_power,
                "equity": snap.equity,
                "agentic_allowed": snap.agentic_allowed,
            },
            indent=2,
        )
    )
    if snap.buying_power < 1.0:
        print(
            "ERROR: buying_power too low — fund the Agentic Account first",
            file=sys.stderr,
        )
        return 1

    quotes = await broker.get_quotes([symbol])
    price = quotes.get(symbol)
    if price is None or price <= 0:
        print(f"ERROR: no quote for {symbol}", file=sys.stderr)
        return 1

    budget = min(max_notional, snap.buying_power * 0.95)
    qty = math.floor((budget / price) * 10_000) / 10_000
    if qty <= 0:
        print(
            f"ERROR: qty rounded to 0 (price={price}, budget={budget})",
            file=sys.stderr,
        )
        return 1

    notional = qty * price
    print(
        f"\nPlanning micro buy: {symbol} qty={qty} @ ~{price} "
        f"notional≈${notional:.2f} (cap=${max_notional:.2f})"
    )
    print("Flow: review_equity_order → place_equity_order (via execute_approved)")

    decision = RiskDecision(
        signal_id=str(uuid4()),
        symbol=symbol,
        side="buy",
        approved=True,
        reason_codes=[RiskReasonCode.APPROVED, RiskReasonCode.NOTIONAL_CAP],
        sized_qty=qty,
        max_notional=notional,
        limit_price=round(price * 1.002, 4),
        notes="smoke_live_micro_order",
    )
    results = await execute_approved([decision], broker)
    if not results:
        print("ERROR: no order result", file=sys.stderr)
        return 1

    result = results[0]
    print("\n=== place result ===")
    print(result.model_dump_json(indent=2))
    if result.status.value == "rejected":
        print("ERROR: order rejected", file=sys.stderr)
        return 1
    print("\nOK: micro live order smoke completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
