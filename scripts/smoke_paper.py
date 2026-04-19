#!/usr/bin/env python3
"""Paper smoke script — no API keys required."""

from __future__ import annotations

import asyncio
from pathlib import Path

from sato.brokers.paper import PaperBrokerAdapter
from sato.config import Settings
from sato.graph.builder import run_once

ROOT = Path(__file__).resolve().parents[1]


async def main() -> int:
    settings = Settings(
        execution_mode="paper",
        allow_live_trading=False,
        xai_api_key="",
        decision_log_path=str(ROOT / "data" / "decisions.jsonl"),
        paper_persist_path="",
        checkpoint_sqlite_path=str(ROOT / "data" / "sato_checkpoints.db"),
    )
    broker = PaperBrokerAdapter(starting_cash=10_000.0)
    result = await run_once(broker=broker, settings=settings, thread_id="smoke-paper")
    print("run_id:", result.get("run_id"))
    print("research_source:", result.get("research_source"))
    print("signals:", len(result.get("signals") or []))
    print("decisions:", len(result.get("risk_decisions") or []))
    print("orders:", len(result.get("order_results") or []))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
