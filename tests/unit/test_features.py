"""Unit tests for feature engineering."""

from __future__ import annotations

from sato.research.data import generate_random_walk_bars
from sato.research.features import compute_features, pairwise_corr, wilder_rsi


def test_wilder_rsi_bounds() -> None:
    bars = generate_random_walk_bars("AAPL", days=80, seed=7)
    closes = [b["close"] for b in bars]
    rsi = wilder_rsi(closes)
    assert 0.0 <= rsi <= 100.0


def test_compute_features_has_core_keys() -> None:
    bars = generate_random_walk_bars("SPY", days=60, seed=1)
    feat = compute_features("SPY", bars)
    assert feat is not None
    d = feat.as_dict()
    for key in ("rsi", "return_1d", "return_5d", "atr", "atr_pct", "realized_vol", "above_sma"):
        assert key in d


def test_pairwise_corr_self() -> None:
    xs = [0.01, -0.02, 0.015, -0.01, 0.005, 0.0, -0.004, 0.008, -0.003, 0.002]
    assert pairwise_corr(xs, xs) > 0.99


def test_features_deterministic() -> None:
    a = compute_features("QQQ", generate_random_walk_bars("QQQ", days=50, seed=99))
    b = compute_features("QQQ", generate_random_walk_bars("QQQ", days=50, seed=99))
    assert a is not None and b is not None
    assert a.rsi == b.rsi
    assert a.return_5d == b.return_5d
