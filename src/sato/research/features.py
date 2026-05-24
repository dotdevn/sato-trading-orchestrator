"""OHLCV feature engineering — Wilder RSI, SMA, returns, ATR, realized vol."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FeatureSnapshot:
    symbol: str
    price: float
    rsi: float
    sma_10: float
    sma_20: float
    return_1d: float
    return_5d: float
    return_20d: float
    atr: float
    atr_pct: float
    realized_vol: float
    above_sma: bool
    extras: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "rsi": self.rsi,
            "sma_10": self.sma_10,
            "sma_20": self.sma_20,
            "return_1d": self.return_1d,
            "return_5d": self.return_5d,
            "return_20d": self.return_20d,
            "atr": self.atr,
            "atr_pct": self.atr_pct,
            "realized_vol": self.realized_vol,
            "above_sma": self.above_sma,
            **self.extras,
        }


def bars_to_closes(bars: list[dict[str, Any]]) -> list[float]:
    closes: list[float] = []
    for b in bars:
        c = b.get("close")
        if c is None:
            c = b.get("c") or b.get("Close")
        if c is not None:
            closes.append(float(c))
    return closes


def _sma(values: list[float], window: int) -> float:
    if not values:
        return 0.0
    w = values[-window:]
    return sum(w) / len(w)


def _returns(closes: list[float], lookback: int) -> float:
    if len(closes) <= lookback or closes[-1 - lookback] == 0:
        return 0.0
    return (closes[-1] - closes[-1 - lookback]) / closes[-1 - lookback]


def wilder_rsi(closes: list[float], period: int = 14) -> float:
    """Wilder RSI. Returns 50 when insufficient history."""
    if len(closes) < period + 1:
        return 50.0
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss < 1e-12:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def average_true_range(bars: list[dict[str, Any]], period: int = 14) -> float:
    """ATR from high/low/close bars. Falls back to close-range proxy."""
    if len(bars) < 2:
        return 0.0
    trs: list[float] = []
    prev_close = float(bars[0].get("close") or bars[0].get("c") or 0.0)
    for b in bars[1:]:
        high = float(b.get("high") or b.get("h") or b.get("close") or prev_close)
        low = float(b.get("low") or b.get("l") or b.get("close") or prev_close)
        close = float(b.get("close") or b.get("c") or prev_close)
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)
        prev_close = close
    if not trs:
        return 0.0
    period = min(period, len(trs))
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def realized_vol(closes: list[float], window: int = 20) -> float:
    """Annualized stdev of log returns over `window` (≈252 trading days)."""
    if len(closes) < 2:
        return 0.0
    rets: list[float] = []
    start = max(1, len(closes) - window)
    for i in range(start, len(closes)):
        if closes[i - 1] <= 0 or closes[i] <= 0:
            continue
        rets.append(math.log(closes[i] / closes[i - 1]))
    if len(rets) < 2:
        return 0.0
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252.0)


def compute_features(
    symbol: str,
    bars: list[dict[str, Any]],
    *,
    atr_lookback: int = 14,
) -> FeatureSnapshot | None:
    """Build a feature snapshot from OHLCV bars. None if too little data."""
    closes = bars_to_closes(bars)
    if len(closes) < 5:
        return None
    price = closes[-1]
    atr = average_true_range(bars, period=atr_lookback)
    sma10 = _sma(closes, 10)
    return FeatureSnapshot(
        symbol=symbol.upper(),
        price=price,
        rsi=wilder_rsi(closes),
        sma_10=sma10,
        sma_20=_sma(closes, 20),
        return_1d=_returns(closes, 1),
        return_5d=_returns(closes, 5),
        return_20d=_returns(closes, 20),
        atr=atr,
        atr_pct=(atr / price) if price > 0 else 0.0,
        realized_vol=realized_vol(closes),
        above_sma=price > sma10,
    )


def daily_returns_from_bars(bars: list[dict[str, Any]]) -> list[float]:
    closes = bars_to_closes(bars)
    if len(closes) < 2:
        return []
    out: list[float] = []
    for i in range(1, len(closes)):
        if closes[i - 1] == 0:
            out.append(0.0)
        else:
            out.append((closes[i] - closes[i - 1]) / closes[i - 1])
    return out


def pairwise_corr(a: list[float], b: list[float]) -> float:
    """Pearson correlation; 0 if insufficient overlap."""
    n = min(len(a), len(b))
    if n < 5:
        return 0.0
    a = a[-n:]
    b = b[-n:]
    mean_a = sum(a) / n
    mean_b = sum(b) / n
    num = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b))
    den_a = math.sqrt(sum((x - mean_a) ** 2 for x in a))
    den_b = math.sqrt(sum((y - mean_b) ** 2 for y in b))
    if den_a < 1e-12 or den_b < 1e-12:
        return 0.0
    return num / (den_a * den_b)
