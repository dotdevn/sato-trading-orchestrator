"""LangGraph node implementations."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import uuid4

from sato.agents.execution import execute_approved
from sato.agents.research import run_research
from sato.brokers.base import BrokerAdapter
from sato.config import RiskConfig, Settings
from sato.models.risk import RiskDecision
from sato.models.signals import MarketSignal
from sato.observability.logging import log_decision
from sato.observability.metrics import METRICS
from sato.research.features import daily_returns_from_bars
from sato.risk.gate import evaluate_signals
from sato.risk.state import resolve_circuit_open, trip_circuit


def make_nodes(broker: BrokerAdapter, settings: Settings) -> dict[str, Any]:
    risk_config = RiskConfig.from_settings(settings)

    async def load_account(state: dict[str, Any]) -> dict[str, Any]:
        portfolio = await broker.get_portfolio()
        run_id = state.get("run_id") or str(uuid4())
        trading_day = state.get("trading_day") or date.today().isoformat()
        halt = resolve_circuit_open(
            settings.circuit_persist_path, trading_day=trading_day
        )
        return {
            "run_id": run_id,
            "trading_day": trading_day,
            "watchlist": state.get("watchlist") or settings.watchlist_symbols,
            "account": portfolio.model_dump(mode="json"),
            "daily_pnl": portfolio.daily_pnl,
            "day_trades_used": portfolio.day_trades_used,
            "circuit_open": halt.circuit_open,
            "execution_mode": settings.execution_mode,
            "order_results": state.get("order_results") or [],
            "signals": [],
            "risk_decisions": [],
            "error": None,
        }

    async def research(state: dict[str, Any]) -> dict[str, Any]:
        watchlist = state.get("watchlist") or settings.watchlist_symbols
        signals, source = await run_research(broker, watchlist, settings)
        METRICS.signals_generated += len(signals)
        if source == "llm":
            METRICS.research_llm += 1
        else:
            METRICS.research_fallback += 1
        return {
            "signals": [s.model_dump(mode="json") for s in signals],
            "research_source": source,
        }

    async def risk_gate(state: dict[str, Any]) -> dict[str, Any]:
        from sato.models.account import PortfolioSnapshot

        account = PortfolioSnapshot.model_validate(state["account"])
        signals = [MarketSignal.model_validate(s) for s in state.get("signals") or []]
        circuit_open = bool(state.get("circuit_open"))

        # Correlation inputs from historicals
        returns_by_symbol: dict[str, list[float]] = {}
        watch = state.get("watchlist") or settings.watchlist_symbols
        for sym in watch:
            try:
                bars = await broker.get_historicals(sym)
                returns_by_symbol[sym.upper()] = daily_returns_from_bars(bars)
            except Exception:
                continue

        day_trade_symbols: set[str] | None = None
        if hasattr(broker, "same_day_round_trip_symbols"):
            day_trade_symbols = broker.same_day_round_trip_symbols()

        decisions = evaluate_signals(
            signals,
            account,
            risk_config,
            circuit_open=circuit_open,
            min_confidence=settings.min_confidence,
            day_trade_symbols=day_trade_symbols,
            returns_by_symbol=returns_by_symbol,
            budgeted=True,
        )
        approved = sum(1 for d in decisions if d.approved)
        rejected = len(decisions) - approved
        METRICS.record_decisions(approved, rejected)
        from sato.models.risk import RiskReasonCode

        tripped = any(
            RiskReasonCode.CIRCUIT_OPEN in d.reason_codes
            or RiskReasonCode.DAILY_LOSS_USD in d.reason_codes
            or RiskReasonCode.DAILY_LOSS_PCT in d.reason_codes
            for d in decisions
        )
        if tripped:
            METRICS.circuit_trips += 1
            circuit_open = True
            trip_circuit(
                settings.circuit_persist_path,
                reason="daily_loss_or_circuit",
                trading_day=state.get("trading_day"),
            )

        return {
            "risk_decisions": [d.model_dump(mode="json") for d in decisions],
            "circuit_open": circuit_open,
        }

    async def execute(state: dict[str, Any]) -> dict[str, Any]:
        decisions = [
            RiskDecision.model_validate(d) for d in state.get("risk_decisions") or []
        ]
        results = await execute_approved(decisions, broker)
        METRICS.orders_placed += len(results)
        from sato.models.orders import OrderStatus

        METRICS.orders_filled += sum(1 for r in results if r.status == OrderStatus.FILLED)
        METRICS.orders_rejected += sum(
            1 for r in results if r.status == OrderStatus.REJECTED
        )
        # Refresh account after fills
        portfolio = await broker.get_portfolio()
        return {
            "order_results": [r.model_dump(mode="json") for r in results],
            "account": portfolio.model_dump(mode="json"),
            "daily_pnl": portfolio.daily_pnl,
        }

    async def finalize(state: dict[str, Any]) -> dict[str, Any]:
        log_decision(
            settings.decision_log_path,
            {
                "run_id": state.get("run_id"),
                "trading_day": state.get("trading_day"),
                "execution_mode": state.get("execution_mode"),
                "research_source": state.get("research_source"),
                "account": state.get("account"),
                "signals": state.get("signals"),
                "risk_decisions": state.get("risk_decisions"),
                "order_results": state.get("order_results"),
                "circuit_open": state.get("circuit_open"),
                "daily_pnl": state.get("daily_pnl"),
                "metrics": METRICS.as_dict(),
            },
        )
        return {}

    return {
        "load_account": load_account,
        "research": research,
        "risk_gate": risk_gate,
        "execute": execute,
        "finalize": finalize,
    }
