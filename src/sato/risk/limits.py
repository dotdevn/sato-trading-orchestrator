"""Exposure and portfolio limit checks."""

from __future__ import annotations

from sato.config import RiskConfig
from sato.models.account import PortfolioSnapshot
from sato.models.risk import RiskReasonCode
from sato.models.signals import MarketSignal, SignalSide


def check_max_open_positions(
    portfolio: PortfolioSnapshot,
    signal: MarketSignal,
    config: RiskConfig,
) -> RiskReasonCode | None:
    """Block new buys that would exceed max open positions."""
    if signal.side != SignalSide.BUY:
        return None
    existing = portfolio.position_for(signal.symbol)
    if existing and abs(existing.quantity) > 1e-9:
        return None  # adding to existing doesn't count as new open
    if portfolio.open_position_count >= config.max_open_positions:
        return RiskReasonCode.MAX_OPEN_POSITIONS
    return None


def check_gross_exposure(
    portfolio: PortfolioSnapshot,
    additional_notional: float,
    config: RiskConfig,
) -> RiskReasonCode | None:
    max_gross = portfolio.equity * config.max_gross_exposure_pct
    if portfolio.gross_exposure + additional_notional > max_gross + 1e-6:
        return RiskReasonCode.GROSS_EXPOSURE
    return None


def check_buying_power(
    portfolio: PortfolioSnapshot,
    notional: float,
    side: SignalSide,
) -> RiskReasonCode | None:
    if side == SignalSide.BUY and notional > portfolio.buying_power + 1e-6:
        return RiskReasonCode.INSUFFICIENT_BUYING_POWER
    return None


def check_sellable(
    portfolio: PortfolioSnapshot,
    signal: MarketSignal,
    qty: float,
) -> RiskReasonCode | None:
    if signal.side != SignalSide.SELL:
        return None
    pos = portfolio.position_for(signal.symbol)
    if pos is None or qty > pos.sellable_qty + 1e-9:
        return RiskReasonCode.INSUFFICIENT_SHARES
    return None
