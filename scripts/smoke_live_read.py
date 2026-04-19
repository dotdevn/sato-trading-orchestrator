#!/usr/bin/env python3
"""Live-read smoke — portfolio/quotes only; no orders.

Requires:
  EXECUTION_MODE=live
  ALLOW_LIVE_TRADING=true
  ROBINHOOD_MCP_ACCESS_TOKEN
  ROBINHOOD_AGENTIC_ACCOUNT_ID
"""

from __future__ import annotations

import asyncio
import json
import sys

from sato.brokers.robinhood_mcp import RobinhoodMCPAdapter
from sato.config import Settings, get_settings


async def main() -> int:
    get_settings.cache_clear()
    settings = Settings()
    if not settings.is_live_trading_enabled():
        print(
            "ERROR: Set EXECUTION_MODE=live and ALLOW_LIVE_TRADING=true",
            file=sys.stderr,
        )
        return 1
    if not settings.has_mcp_token:
        print(
            "NOTE: No env/cached token yet — live adapter will open browser OAuth "
            "on first connect (or set ROBINHOOD_MCP_ACCESS_TOKEN).",
            file=sys.stderr,
        )
    if not settings.has_agentic_account_id:
        print("ERROR: ROBINHOOD_AGENTIC_ACCOUNT_ID is required", file=sys.stderr)
        return 1

    broker = RobinhoodMCPAdapter(settings=settings)
    try:
        accounts = await broker.get_accounts()
        print("=== get_accounts ===")
        print(json.dumps(accounts, indent=2, default=str)[:4000])

        snap = await broker.get_portfolio()
        print("\n=== portfolio ===")
        print(
            json.dumps(
                {
                    "account_id": snap.account_id,
                    "equity": snap.equity,
                    "cash": snap.cash,
                    "buying_power": snap.buying_power,
                    "agentic_allowed": snap.agentic_allowed,
                    "daily_pnl": snap.daily_pnl,
                    "positions": [p.model_dump(mode="json") for p in snap.positions],
                },
                indent=2,
            )
        )

        symbols = settings.watchlist_symbols[:5] or ["SPY"]
        quotes = await broker.get_quotes(symbols)
        print("\n=== quotes ===")
        print(json.dumps(quotes, indent=2))

        tradability = await broker.get_tradability(symbols)
        print("\n=== tradability ===")
        print(json.dumps(tradability, indent=2))
    except Exception as exc:
        print(f"ERROR: live read failed: {exc}", file=sys.stderr)
        if "401" in str(exc):
            print(
                "Hint: refresh ROBINHOOD_MCP_ACCESS_TOKEN and retry.",
                file=sys.stderr,
            )
        return 1

    if not quotes:
        print("ERROR: no quotes returned", file=sys.stderr)
        return 1

    print("\nOK: live read smoke passed")
    if snap.buying_power <= 0:
        print(
            "WARN: buying_power is 0 — fund the Agentic Account before placing orders"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
