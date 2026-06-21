"""Unit tests for deterministic risk gate."""

from __future__ import annotations

import pytest

from sato.config import RiskConfig
from sato.models.account import PortfolioSnapshot, Position
from sato.models.risk import RiskReasonCode
from sato.models.signals import MarketSignal, SignalSide
from sato.risk.gate import evaluate_signal, evaluate_signals
from sato.risk.sizing import size_shares


def _portfolio(
    *,
    equity: float = 10_000.0,
    cash: float = 10_000.0,
    positions: list[Position] | None = None,
    daily_pnl: float = 0.0,
    day_trades_used: int = 0,
) -> PortfolioSnapshot:
    return PortfolioSnapshot(
        equity=equity,
        cash=cash,
        buying_power=cash,
        positions=positions or [],
        daily_pnl=daily_pnl,
        day_trades_used=day_trades_used,
    )


def _buy(symbol: str = "AAPL", price: float = 100.0, conf: float = 0.8) -> MarketSignal:
    return MarketSignal(
        symbol=symbol,
        side=SignalSide.BUY,
        confidence=conf,
        price_hint=price,
        tradable=True,
        rationale="test",
    )


@pytest.fixture
def config() -> RiskConfig:
    return RiskConfig(
        max_notional_per_trade_usd=50.0,
        max_position_pct=0.05,
        max_open_positions=3,
        max_daily_loss_usd=25.0,
        max_daily_loss_pct=0.02,
        max_gross_exposure_pct=0.30,
        pdt_equity_threshold_usd=25_000.0,
        max_day_trades=3,
    )


def test_size_shares_notional_cap(config: RiskConfig) -> None:
    qty, notional, notes = size_shares(equity=10_000, price=100, config=config)
    assert qty == 0.5
    assert notional == 50.0
    assert "notional_cap" in notes


def test_size_shares_pct_cap(config: RiskConfig) -> None:
    # equity small so 5% < $50
    qty, notional, notes = size_shares(equity=500, price=100, config=config)
    assert notional == pytest.approx(25.0)
    assert "position_pct_cap" in notes


def test_approve_buy_micro(config: RiskConfig) -> None:
    d = evaluate_signal(_buy(), _portfolio(), config)
    assert d.approved
    assert d.sized_qty == 0.5
    assert RiskReasonCode.APPROVED in d.reason_codes


def test_reject_non_tradable(config: RiskConfig) -> None:
    sig = _buy()
    sig = sig.model_copy(update={"tradable": False})
    d = evaluate_signal(sig, _portfolio(), config)
    assert not d.approved
    assert RiskReasonCode.NON_TRADABLE in d.reason_codes


def test_reject_unknown_price(config: RiskConfig) -> None:
    sig = _buy()
    sig = sig.model_copy(update={"price_hint": None})
    d = evaluate_signal(sig, _portfolio(), config)
    assert RiskReasonCode.UNKNOWN_PRICE in d.reason_codes


def test_reject_max_open_positions(config: RiskConfig) -> None:
    positions = [
        Position(symbol="SPY", quantity=1, market_value=100),
        Position(symbol="QQQ", quantity=1, market_value=100),
        Position(symbol="MSFT", quantity=1, market_value=100),
    ]
    d = evaluate_signal(_buy("NVDA"), _portfolio(positions=positions), config)
    assert not d.approved
    assert RiskReasonCode.MAX_OPEN_POSITIONS in d.reason_codes


def test_allow_add_to_existing_when_at_max_opens(config: RiskConfig) -> None:
    positions = [
        Position(symbol="AAPL", quantity=1, market_value=100),
        Position(symbol="QQQ", quantity=1, market_value=100),
        Position(symbol="MSFT", quantity=1, market_value=100),
    ]
    d = evaluate_signal(_buy("AAPL"), _portfolio(positions=positions), config)
    assert d.approved


def test_daily_loss_usd_circuit(config: RiskConfig) -> None:
    d = evaluate_signal(
        _buy(),
        _portfolio(daily_pnl=-25.0),
        config,
    )
    assert not d.approved
    assert RiskReasonCode.DAILY_LOSS_USD in d.reason_codes


def test_daily_loss_pct_circuit(config: RiskConfig) -> None:
    # 2% of 1000 = 20; loss of 20 trips pct
    d = evaluate_signal(
        _buy(price=50),
        _portfolio(equity=1000, cash=1000, daily_pnl=-20.0),
        config,
    )
    assert not d.approved
    assert RiskReasonCode.DAILY_LOSS_PCT in d.reason_codes


def test_circuit_open_flag(config: RiskConfig) -> None:
    d = evaluate_signal(_buy(), _portfolio(), config, circuit_open=True)
    assert RiskReasonCode.CIRCUIT_OPEN in d.reason_codes


def test_gross_exposure(config: RiskConfig) -> None:
    # max gross = 30% of 10k = 3000; already at 2990 + 50 buy would exceed
    positions = [
        Position(symbol="SPY", quantity=1, market_value=2990),
    ]
    d = evaluate_signal(_buy("AAPL", price=100), _portfolio(positions=positions), config)
    assert not d.approved
    assert RiskReasonCode.GROSS_EXPOSURE in d.reason_codes


def test_insufficient_buying_power(config: RiskConfig) -> None:
    d = evaluate_signal(
        _buy(price=100),
        _portfolio(equity=10_000, cash=10),
        config,
    )
    assert RiskReasonCode.INSUFFICIENT_BUYING_POWER in d.reason_codes


def test_sell_insufficient_shares(config: RiskConfig) -> None:
    sig = MarketSignal(
        symbol="AAPL",
        side=SignalSide.SELL,
        confidence=0.9,
        price_hint=190.0,
        tradable=True,
    )
    d = evaluate_signal(sig, _portfolio(), config)
    assert RiskReasonCode.INSUFFICIENT_SHARES in d.reason_codes


def test_sell_uses_shares_available_for_sells(config: RiskConfig) -> None:
    pos = Position(
        symbol="AAPL",
        quantity=10,
        shares_available_for_sells=2,
        average_cost=100,
        market_value=380,
    )
    sig = MarketSignal(
        symbol="AAPL",
        side=SignalSide.SELL,
        confidence=0.9,
        price_hint=190.0,
        tradable=True,
    )
    d = evaluate_signal(sig, _portfolio(positions=[pos]), config)
    assert d.approved
    # notional cap 50 / 190 ≈ 0.2631, and sellable is 2 → qty capped by notional
    assert d.sized_qty <= 2
    assert d.sized_qty * 190 <= 50 + 1e-6


def test_day_trade_limit_under_25k(config: RiskConfig) -> None:
    pos = Position(symbol="AAPL", quantity=5, shares_available_for_sells=5, market_value=950)
    sig = MarketSignal(
        symbol="AAPL",
        side=SignalSide.SELL,
        confidence=0.9,
        price_hint=190.0,
        tradable=True,
    )
    d = evaluate_signal(
        sig,
        _portfolio(equity=10_000, cash=5_000, positions=[pos], day_trades_used=3),
        config,
    )
    assert not d.approved
    assert RiskReasonCode.DAY_TRADE_LIMIT in d.reason_codes


def test_day_trade_ok_above_25k(config: RiskConfig) -> None:
    pos = Position(symbol="AAPL", quantity=5, shares_available_for_sells=5, market_value=950)
    sig = MarketSignal(
        symbol="AAPL",
        side=SignalSide.SELL,
        confidence=0.9,
        price_hint=190.0,
        tradable=True,
    )
    d = evaluate_signal(
        sig,
        _portfolio(equity=30_000, cash=20_000, positions=[pos], day_trades_used=10),
        config,
    )
    assert d.approved


def test_batch_respects_max_open_positions(config: RiskConfig) -> None:
    signals = [
        _buy("AAPL", 100),
        _buy("MSFT", 100),
        _buy("NVDA", 100),
        _buy("SPY", 100),
    ]
    decisions = evaluate_signals(signals, _portfolio(), config)
    approved = [d for d in decisions if d.approved]
    assert len(approved) == 3
    assert not decisions[-1].approved
    assert (
        RiskReasonCode.MAX_OPEN_POSITIONS in decisions[-1].reason_codes
        or RiskReasonCode.BUDGET_SKIPPED in decisions[-1].reason_codes
    )


def test_below_min_confidence(config: RiskConfig) -> None:
    d = evaluate_signal(_buy(conf=0.1), _portfolio(), config, min_confidence=0.5)
    assert RiskReasonCode.BELOW_MIN_CONFIDENCE in d.reason_codes


def test_vol_targeted_sizing(config: RiskConfig) -> None:
    cfg = config.model_copy(update={"risk_per_trade_pct": 0.01, "max_notional_per_trade_usd": 500})
    qty, notional, notes = size_shares(
        equity=10_000, price=100, config=cfg, atr=2.0
    )
    # risk_dollars = 100; qty = 50; notional = 5000 → capped to 500
    assert "vol_target" in notes
    assert notional == pytest.approx(500.0)
    assert qty == pytest.approx(5.0)


def test_name_concentration(config: RiskConfig) -> None:
    cfg = config.model_copy(update={"max_name_pct": 0.01})
    # $50 trade on 10k equity = 0.5% ok if empty; with existing 100 MV + 50 = 1.5% > 1%
    positions = [Position(symbol="AAPL", quantity=1, market_value=100)]
    d = evaluate_signal(_buy("AAPL", price=100), _portfolio(positions=positions), cfg)
    assert not d.approved
    assert RiskReasonCode.NAME_CONCENTRATION in d.reason_codes


def test_correlation_haircut(config: RiskConfig) -> None:
    cfg = config.model_copy(update={"max_pairwise_corr": 0.5})
    rets = [0.01, -0.02, 0.015, -0.01, 0.005, 0.0, -0.004, 0.008, -0.003, 0.002]
    positions = [Position(symbol="SPY", quantity=1, market_value=100)]
    d = evaluate_signal(
        _buy("QQQ", price=100),
        _portfolio(positions=positions),
        cfg,
        returns_by_symbol={"SPY": rets, "QQQ": list(rets)},
    )
    assert not d.approved
    assert RiskReasonCode.CORRELATION_HAIRCUT in d.reason_codes


def test_day_trade_skipped_when_not_same_day(config: RiskConfig) -> None:
    pos = Position(symbol="AAPL", quantity=5, shares_available_for_sells=5, market_value=950)
    sig = MarketSignal(
        symbol="AAPL",
        side=SignalSide.SELL,
        confidence=0.9,
        price_hint=190.0,
        tradable=True,
    )
    d = evaluate_signal(
        sig,
        _portfolio(equity=10_000, cash=5_000, positions=[pos], day_trades_used=3),
        config,
        would_be_day_trade=False,
    )
    assert d.approved


def test_circuit_persist_roundtrip(tmp_path) -> None:
    from sato.risk.state import clear_risk_state, load_risk_state, trip_circuit

    path = tmp_path / "risk_state.json"
    trip_circuit(path, reason="test", trading_day="2026-01-01")
    state = load_risk_state(path)
    assert state.circuit_open
    assert state.reason == "test"
    clear_risk_state(path)
    assert not load_risk_state(path).circuit_open


def test_budgeted_prefers_higher_confidence(config: RiskConfig) -> None:
    signals = [
        _buy("LOW", 100, conf=0.56),
        _buy("HIGH", 100, conf=0.95),
        _buy("MID", 100, conf=0.70),
        _buy("SKIP", 100, conf=0.60),
    ]
    signals[0] = signals[0].model_copy(update={"features": {"score": 0.01}})
    signals[1] = signals[1].model_copy(update={"features": {"score": 0.50}})
    signals[2] = signals[2].model_copy(update={"features": {"score": 0.20}})
    signals[3] = signals[3].model_copy(update={"features": {"score": 0.05}})
    decisions = evaluate_signals(signals, _portfolio(), config, budgeted=True)
    by_sym = {d.symbol: d for d in decisions}
    assert by_sym["HIGH"].approved
    assert by_sym["MID"].approved
    assert by_sym["SKIP"].approved  # 3rd by priority
    assert not by_sym["LOW"].approved
    assert RiskReasonCode.BUDGET_SKIPPED in by_sym["LOW"].reason_codes
