"""Bar-replay backtester for research signal hygiene (not a live execution path)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sato.config import RiskConfig
from sato.models.account import PortfolioSnapshot, Position
from sato.models.signals import MarketSignal, SignalSide
from sato.research.data import load_or_generate_universe
from sato.research.features import compute_features
from sato.research.metrics import PerformanceMetrics, compute_metrics
from sato.research.signals import rank_cross_section
from sato.risk.gate import evaluate_signals


@dataclass
class OpenLot:
    symbol: str
    qty: float
    entry_price: float
    entry_idx: int


@dataclass
class BacktestResult:
    equity_curve: list[float]
    dates: list[str]
    metrics: PerformanceMetrics
    trades: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "equity_curve": self.equity_curve,
            "dates": self.dates,
            "metrics": self.metrics.as_dict(),
            "trades": self.trades,
        }

    def write_json(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.as_dict(), indent=2), encoding="utf-8")


def run_backtest(
    *,
    symbols: list[str] | None = None,
    days: int = 252,
    seed: int = 42,
    starting_cash: float = 10_000.0,
    top_k: int = 2,
    min_confidence: float = 0.55,
    risk_config: RiskConfig | None = None,
    cost_bps: float = 5.0,
    fixture_dir: Path | None = None,
    atr_lookback: int = 14,
    max_hold_days: int = 10,
) -> BacktestResult:
    """
    Replay ranked cross-sectional signals bar-by-bar with risk-sized fills.

    Uses next-bar open approximation via same-bar close for simplicity (hygiene,
    not microstructure research). Applies `cost_bps` round-trip friction.
    """
    universe = load_or_generate_universe(
        symbols, days=days, seed=seed, fixture_dir=fixture_dir
    )
    symbols = list(universe.keys())
    n = min(len(universe[s]) for s in symbols)
    config = risk_config or RiskConfig()
    # Loosen micro caps for offline eval so sizing isn't always $50
    if risk_config is None:
        config = RiskConfig(
            max_notional_per_trade_usd=500.0,
            max_position_pct=0.10,
            max_open_positions=3,
            max_gross_exposure_pct=0.50,
            max_daily_loss_usd=500.0,
            max_daily_loss_pct=0.10,
        )

    cash = starting_cash
    lots: dict[str, OpenLot] = {}
    equity_curve: list[float] = []
    dates: list[str] = []
    trades: list[dict[str, Any]] = []
    trade_pnls: list[float] = []
    holding_days: list[float] = []
    traded_notional = 0.0
    cost_frac = cost_bps / 10_000.0

    # Need enough history for features
    warm = max(25, atr_lookback + 5)

    for i in range(warm, n):
        # Mark to market
        mtm = cash
        for sym, lot in lots.items():
            px = float(universe[sym][i]["close"])
            mtm += lot.qty * px
        equity_curve.append(mtm)
        dates.append(str(universe[symbols[0]][i].get("date") or i))

        features = {}
        for sym in symbols:
            bars = universe[sym][: i + 1]
            feat = compute_features(sym, bars, atr_lookback=atr_lookback)
            if feat:
                features[sym] = feat

        signals = rank_cross_section(
            features,
            top_k=top_k,
            min_confidence=min_confidence,
            min_buy_score=-0.05,
        )

        # Time-stop exits for hygiene (force turnover / closed-trade metrics)
        for sym, lot in list(lots.items()):
            if i - lot.entry_idx >= max_hold_days and sym in features:
                feat = features[sym]
                signals.insert(
                    0,
                    MarketSignal(
                        symbol=sym,
                        side=SignalSide.SELL,
                        confidence=0.8,
                        horizon="swing",
                        rationale=f"max_hold_{max_hold_days}d",
                        features=feat.as_dict(),
                        price_hint=feat.price,
                        tradable=True,
                    ),
                )

        positions = [
            Position(
                symbol=lot.symbol,
                quantity=lot.qty,
                average_cost=lot.entry_price,
                market_value=lot.qty * float(universe[lot.symbol][i]["close"]),
                shares_available_for_sells=lot.qty,
            )
            for lot in lots.values()
        ]
        portfolio = PortfolioSnapshot(
            equity=mtm,
            cash=cash,
            buying_power=cash,
            positions=positions,
            daily_pnl=0.0,
            day_trades_used=0,
        )

        decisions = evaluate_signals(
            signals, portfolio, config, min_confidence=min_confidence
        )

        for sig, dec in zip(signals, decisions):
            if not dec.approved or dec.sized_qty <= 0:
                continue
            px = float(universe[sig.symbol][i]["close"])
            qty = dec.sized_qty
            if sig.side == SignalSide.BUY:
                notional = qty * px
                fee = notional * cost_frac
                if notional + fee > cash + 1e-9:
                    continue
                cash -= notional + fee
                traded_notional += notional
                existing = lots.get(sig.symbol)
                if existing:
                    new_qty = existing.qty + qty
                    existing.entry_price = (
                        existing.entry_price * existing.qty + px * qty
                    ) / new_qty
                    existing.qty = new_qty
                else:
                    lots[sig.symbol] = OpenLot(sig.symbol, qty, px, i)
                trades.append(
                    {
                        "i": i,
                        "date": dates[-1],
                        "symbol": sig.symbol,
                        "side": "buy",
                        "qty": qty,
                        "price": px,
                    }
                )
            else:
                lot = lots.get(sig.symbol)
                if not lot:
                    continue
                sell_qty = min(qty, lot.qty)
                notional = sell_qty * px
                fee = notional * cost_frac
                pnl = (px - lot.entry_price) * sell_qty - fee
                cash += notional - fee
                traded_notional += notional
                trade_pnls.append(pnl)
                holding_days.append(float(i - lot.entry_idx))
                lot.qty -= sell_qty
                if lot.qty <= 1e-9:
                    del lots[sig.symbol]
                trades.append(
                    {
                        "i": i,
                        "date": dates[-1],
                        "symbol": sig.symbol,
                        "side": "sell",
                        "qty": sell_qty,
                        "price": px,
                        "pnl": round(pnl, 4),
                    }
                )

    # Final mark
    if n > warm:
        mtm = cash
        for sym, lot in lots.items():
            mtm += lot.qty * float(universe[sym][n - 1]["close"])
        if equity_curve:
            equity_curve[-1] = mtm

    metrics = compute_metrics(
        equity_curve,
        trade_pnls=trade_pnls,
        holding_days=holding_days,
        traded_notional=traded_notional,
        starting_equity=starting_cash,
    )
    metrics = PerformanceMetrics(
        total_return=metrics.total_return,
        sharpe=metrics.sharpe,
        max_drawdown=metrics.max_drawdown,
        hit_rate=metrics.hit_rate,
        turnover=metrics.turnover,
        avg_holding_days=metrics.avg_holding_days,
        n_trades=len(trades),
        n_days=metrics.n_days,
    )
    return BacktestResult(
        equity_curve=equity_curve,
        dates=dates,
        metrics=metrics,
        trades=trades,
    )
