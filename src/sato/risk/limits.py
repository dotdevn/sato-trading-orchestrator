"""Exposure and portfolio limit checks."""

from __future__ import annotations

from sato.config import RiskConfig
from sato.models.account import PortfolioSnapshot
from sato.models.risk import RiskReasonCode
from sato.models.signals import MarketSignal, SignalSide
from sato.research.features import daily_returns_from_bars, pairwise_corr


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


def check_max_name_pct(
    portfolio: PortfolioSnapshot,
    signal: MarketSignal,
    additional_notional: float,
    config: RiskConfig,
) -> RiskReasonCode | None:
    """Block buys that would push a single name above max_name_pct of equity."""
    if signal.side != SignalSide.BUY or config.max_name_pct <= 0:
        return None
    if portfolio.equity <= 0:
        return RiskReasonCode.NAME_CONCENTRATION
    existing = portfolio.position_for(signal.symbol)
    current = existing.market_value if existing else 0.0
    if (current + additional_notional) / portfolio.equity > config.max_name_pct + 1e-9:
        return RiskReasonCode.NAME_CONCENTRATION
    return None


def check_correlation(
    signal: MarketSignal,
    portfolio: PortfolioSnapshot,
    config: RiskConfig,
    returns_by_symbol: dict[str, list[float]] | None,
) -> RiskReasonCode | None:
    """Reject buys highly correlated with an existing open name."""
    if signal.side != SignalSide.BUY or not returns_by_symbol:
        return None
    if config.max_pairwise_corr <= 0:
        return None
    candidate = returns_by_symbol.get(signal.symbol.upper())
    if not candidate:
        return None
    for pos in portfolio.positions:
        if abs(pos.quantity) < 1e-9:
            continue
        if pos.symbol.upper() == signal.symbol.upper():
            continue
        other = returns_by_symbol.get(pos.symbol.upper())
        if not other:
            continue
        corr = pairwise_corr(candidate, other)
        if corr >= config.max_pairwise_corr:
            return RiskReasonCode.CORRELATION_HAIRCUT
    return None


def returns_map_from_bars(
    bars_by_symbol: dict[str, list[dict]],
) -> dict[str, list[float]]:
    return {sym.upper(): daily_returns_from_bars(bars) for sym, bars in bars_by_symbol.items()}
