"""Unit tests for cross-sectional research signals."""

from __future__ import annotations

from sato.models.signals import SignalSide
from sato.research.data import generate_random_walk_bars
from sato.research.features import compute_features
from sato.research.signals import rank_cross_section, score_features


def test_rank_emits_buys_with_features() -> None:
    features = {}
    for sym in ("SPY", "QQQ", "AAPL", "MSFT", "NVDA"):
        bars = generate_random_walk_bars(sym, days=80, seed=3)
        feat = compute_features(sym, bars)
        assert feat is not None
        features[sym] = feat
    signals = rank_cross_section(features, top_k=2, min_confidence=0.5, min_buy_score=-1.0)
    buys = [s for s in signals if s.side == SignalSide.BUY]
    assert len(buys) <= 2
    for s in buys:
        assert "rsi" in s.features
        assert s.price_hint and s.price_hint > 0


def test_score_is_finite() -> None:
    bars = generate_random_walk_bars("AAPL", days=60, seed=5)
    feat = compute_features("AAPL", bars)
    assert feat is not None
    s = score_features(feat)
    assert -2.0 < s < 2.0
