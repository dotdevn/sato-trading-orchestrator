"""Broker factory — paper by default; live only with double flag."""

from __future__ import annotations

import logging

from sato.brokers.base import BrokerAdapter
from sato.brokers.paper import PaperBrokerAdapter
from sato.config import Settings, get_settings

logger = logging.getLogger(__name__)


def create_broker(settings: Settings | None = None) -> BrokerAdapter:
    settings = settings or get_settings()
    if settings.is_live_trading_enabled():
        logger.warning(
            "LIVE TRADING ENABLED — real orders via Robinhood MCP "
            "(max notional=$%.2f)",
            settings.effective_max_notional(),
        )
        from sato.brokers.robinhood_mcp import RobinhoodMCPAdapter

        return RobinhoodMCPAdapter(settings=settings)

    if settings.execution_mode == "live" and not settings.allow_live_trading:
        raise RuntimeError("Live trading blocked: ALLOW_LIVE_TRADING is false")

    logger.info("Running in PAPER mode")
    return PaperBrokerAdapter(
        starting_cash=settings.paper_starting_cash,
        persist_path=settings.paper_persist_path or None,
    )
