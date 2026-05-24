"""Synthetic / fixture market data for offline backtests and CI."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any


DEFAULT_SYMBOLS = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA"]

# Distinct drift/vol seeds so symbols aren't perfectly correlated.
_SYMBOL_PARAMS: dict[str, tuple[float, float, float]] = {
    # drift_daily, vol_daily, start_price
    "SPY": (0.00035, 0.008, 500.0),
    "QQQ": (0.00045, 0.011, 430.0),
    "AAPL": (0.00040, 0.014, 180.0),
    "MSFT": (0.00038, 0.012, 400.0),
    "NVDA": (0.00055, 0.022, 110.0),
}


def generate_random_walk_bars(
    symbol: str,
    *,
    days: int = 252,
    seed: int = 42,
    start: date | None = None,
) -> list[dict[str, Any]]:
    """
    Deterministic geometric random walk with mild drift.

    Seeded per (symbol, seed) so CI assertions are stable.
    """
    sym = symbol.upper()
    drift, vol, px0 = _SYMBOL_PARAMS.get(sym, (0.0003, 0.015, 100.0))
    rng = random.Random(seed + sum(ord(c) for c in sym))
    start = start or date(2024, 1, 2)
    bars: list[dict[str, Any]] = []
    px = px0
    d = start
    for i in range(days):
        # Skip weekends
        while d.weekday() >= 5:
            d += timedelta(days=1)
        shock = rng.gauss(drift, vol)
        open_px = px
        close = max(0.5, px * math.exp(shock))
        high = max(open_px, close) * (1.0 + abs(rng.gauss(0, vol * 0.3)))
        low = min(open_px, close) * (1.0 - abs(rng.gauss(0, vol * 0.3)))
        bars.append(
            {
                "symbol": sym,
                "date": d.isoformat(),
                "open": round(open_px, 4),
                "high": round(high, 4),
                "low": round(low, 4),
                "close": round(close, 4),
                "volume": int(1_000_000 + rng.randint(0, 500_000) + i * 100),
            }
        )
        px = close
        d += timedelta(days=1)
    return bars


def load_or_generate_universe(
    symbols: list[str] | None = None,
    *,
    days: int = 252,
    seed: int = 42,
    fixture_dir: Path | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Load CSV fixtures if present; otherwise generate seeded walks."""
    symbols = [s.upper() for s in (symbols or DEFAULT_SYMBOLS)]
    out: dict[str, list[dict[str, Any]]] = {}
    for sym in symbols:
        if fixture_dir:
            csv_path = fixture_dir / f"{sym}.csv"
            if csv_path.exists():
                out[sym] = _read_csv_bars(csv_path, sym)
                continue
        out[sym] = generate_random_walk_bars(sym, days=days, seed=seed)
    return out


def _read_csv_bars(path: Path, symbol: str) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").strip().splitlines()
    if not lines:
        return []
    header = [h.strip().lower() for h in lines[0].split(",")]
    bars: list[dict[str, Any]] = []
    for line in lines[1:]:
        parts = [p.strip() for p in line.split(",")]
        row = dict(zip(header, parts))
        bars.append(
            {
                "symbol": symbol,
                "date": row.get("date") or row.get("timestamp"),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": int(float(row.get("volume") or 0)),
            }
        )
    return bars


def write_fixture_csvs(
    out_dir: Path,
    *,
    days: int = 252,
    seed: int = 42,
    symbols: list[str] | None = None,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    universe = load_or_generate_universe(symbols, days=days, seed=seed)
    for sym, bars in universe.items():
        path = out_dir / f"{sym}.csv"
        lines = ["date,open,high,low,close,volume"]
        for b in bars:
            lines.append(
                f"{b['date']},{b['open']},{b['high']},{b['low']},{b['close']},{b['volume']}"
            )
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
