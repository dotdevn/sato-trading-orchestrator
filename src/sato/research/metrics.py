"""Performance metrics for offline backtest hygiene."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class PerformanceMetrics:
    total_return: float
    sharpe: float
    max_drawdown: float
    hit_rate: float
    turnover: float
    avg_holding_days: float
    n_trades: int
    n_days: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_metrics(
    equity_curve: list[float],
    *,
    trade_pnls: list[float] | None = None,
    holding_days: list[float] | None = None,
    traded_notional: float = 0.0,
    starting_equity: float = 10_000.0,
) -> PerformanceMetrics:
    if not equity_curve:
        return PerformanceMetrics(
            total_return=0.0,
            sharpe=0.0,
            max_drawdown=0.0,
            hit_rate=0.0,
            turnover=0.0,
            avg_holding_days=0.0,
            n_trades=0,
            n_days=0,
        )

    start = equity_curve[0] if equity_curve[0] > 0 else starting_equity
    end = equity_curve[-1]
    total_return = (end - start) / start if start else 0.0

    rets: list[float] = []
    for i in range(1, len(equity_curve)):
        prev = equity_curve[i - 1]
        if prev > 0:
            rets.append((equity_curve[i] - prev) / prev)

    sharpe = 0.0
    if len(rets) >= 2:
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        std = math.sqrt(var)
        if std > 1e-12:
            sharpe = (mean / std) * math.sqrt(252.0)

    peak = equity_curve[0]
    max_dd = 0.0
    for eq in equity_curve:
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak)

    trade_pnls = trade_pnls or []
    wins = sum(1 for p in trade_pnls if p > 0)
    hit_rate = (wins / len(trade_pnls)) if trade_pnls else 0.0
    holding = holding_days or []
    avg_hold = (sum(holding) / len(holding)) if holding else 0.0
    turnover = (traded_notional / start) if start else 0.0

    return PerformanceMetrics(
        total_return=round(total_return, 6),
        sharpe=round(sharpe, 4),
        max_drawdown=round(max_dd, 6),
        hit_rate=round(hit_rate, 4),
        turnover=round(turnover, 4),
        avg_holding_days=round(avg_hold, 2),
        n_trades=len(trade_pnls),
        n_days=len(equity_curve),
    )
