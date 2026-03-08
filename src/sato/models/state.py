"""LangGraph shared state."""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langgraph.graph.message import add_messages


class GraphState(TypedDict, total=False):
    """Shared state across Research → Risk → Execution."""

    messages: Annotated[list[Any], add_messages]
    run_id: str
    trading_day: str
    watchlist: list[str]
    account: dict[str, Any]
    signals: list[dict[str, Any]]
    risk_decisions: list[dict[str, Any]]
    order_results: list[dict[str, Any]]
    daily_pnl: float
    circuit_open: bool
    day_trades_used: int
    execution_mode: str
    error: str | None
    research_source: str  # "llm" | "rule_fallback"
