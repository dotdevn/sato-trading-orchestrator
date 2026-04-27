"""Integration: full graph with paper broker (no live MCP, no LLM key)."""

from __future__ import annotations

import pytest

from sato.brokers.paper import PaperBrokerAdapter
from sato.config import Settings
from sato.graph.builder import build_graph, run_once
from sato.graph.routing import should_execute


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        execution_mode="paper",
        allow_live_trading=False,
        xai_api_key="",
        decision_log_path=str(tmp_path / "decisions.jsonl"),
        paper_persist_path="",
        checkpoint_sqlite_path=str(tmp_path / "ckpt.db"),
        watchlist="AAPL,MSFT,NVDA",
        max_notional_per_trade_usd=50,
        max_open_positions=3,
    )


@pytest.mark.asyncio
async def test_full_paper_graph_run(settings: Settings, tmp_path) -> None:
    broker = PaperBrokerAdapter(
        starting_cash=10_000.0,
        quotes={"AAPL": 100.0, "MSFT": 200.0, "NVDA": 120.0, "SPY": 500.0, "QQQ": 400.0},
    )
    # Bias quotes so rule momentum fires: upward historicals already built-in
    result = await run_once(broker=broker, settings=settings, thread_id="test-run")
    assert result.get("run_id")
    assert result.get("research_source") == "rule_fallback"
    assert "account" in result
    assert isinstance(result.get("signals"), list)
    assert isinstance(result.get("risk_decisions"), list)
    # Decision log written
    log = (tmp_path / "decisions.jsonl").read_text()
    assert "run_id" in log


@pytest.mark.asyncio
async def test_skip_execute_when_all_rejected(settings: Settings) -> None:
    broker = PaperBrokerAdapter(starting_cash=10_000.0, quotes={"AAPL": 100.0})
    # Force circuit via daily loss on broker
    broker.daily_pnl = -100.0
    app = build_graph(broker=broker, settings=settings, use_checkpointer=False)
    result = await app.ainvoke(
        {"run_id": "r1", "watchlist": ["AAPL"], "messages": []},
        config={"configurable": {"thread_id": "t1"}},
    )
    decisions = result.get("risk_decisions") or []
    # If signals exist they should be rejected; orders empty
    assert all(not d.get("approved") for d in decisions) or decisions == []
    assert (result.get("order_results") or []) == []


def test_routing_helper() -> None:
    assert should_execute({"risk_decisions": [{"approved": False}]}) == "finalize"
    assert should_execute({"risk_decisions": [{"approved": True}]}) == "execute"
    assert should_execute({"risk_decisions": []}) == "finalize"


def test_ci_forbids_live(settings: Settings) -> None:
    live = settings.model_copy(update={"execution_mode": "live", "allow_live_trading": True})
    with pytest.raises(RuntimeError):
        live.assert_safe_for_ci()
