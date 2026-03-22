"""Circuit breakers and PDT-inspired day-trade guard."""

from __future__ import annotations

from sato.config import RiskConfig
from sato.models.account import PortfolioSnapshot
from sato.models.risk import RiskReasonCode


def check_circuit_breaker(
    portfolio: PortfolioSnapshot,
    config: RiskConfig,
    *,
    circuit_open: bool = False,
) -> RiskReasonCode | None:
    if circuit_open:
        return RiskReasonCode.CIRCUIT_OPEN

    loss = -portfolio.daily_pnl if portfolio.daily_pnl < 0 else 0.0
    if loss >= config.max_daily_loss_usd:
        return RiskReasonCode.DAILY_LOSS_USD

    if portfolio.equity > 0:
        loss_pct = loss / portfolio.equity
        if loss_pct >= config.max_daily_loss_pct:
            return RiskReasonCode.DAILY_LOSS_PCT
    return None


def check_day_trade_limit(
    portfolio: PortfolioSnapshot,
    config: RiskConfig,
    *,
    would_be_day_trade: bool = False,
) -> RiskReasonCode | None:
    """
    PDT-inspired approximation (documented as such):
    Under $25k equity, block if day_trades_used would exceed max_day_trades.
    """
    if not would_be_day_trade:
        return None
    if portfolio.equity >= config.pdt_equity_threshold_usd:
        return None
    if portfolio.day_trades_used >= config.max_day_trades:
        return RiskReasonCode.DAY_TRADE_LIMIT
    return None


def is_circuit_open(portfolio: PortfolioSnapshot, config: RiskConfig) -> bool:
    return check_circuit_breaker(portfolio, config) is not None
