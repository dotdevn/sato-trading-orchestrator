"""Cross-sectional signal ranking from feature snapshots."""

from __future__ import annotations

from sato.models.signals import MarketSignal, SignalSide
from sato.research.features import FeatureSnapshot


def score_features(feat: FeatureSnapshot) -> float:
    """
    Composite momentum/quality score in roughly [-1, 1].

    Positive favors buys; not marketed as alpha — used for ranking + hygiene.
    """
    mom = 0.45 * feat.return_5d + 0.25 * feat.return_20d + 0.15 * feat.return_1d
    trend = 0.15 if feat.above_sma else -0.10
    # Mild RSI preference: neither washed-out nor euphoric
    if 40.0 <= feat.rsi <= 70.0:
        rsi_term = 0.10
    elif feat.rsi >= 80.0:
        rsi_term = -0.25
    elif feat.rsi <= 30.0:
        rsi_term = -0.05
    else:
        rsi_term = 0.0
    # Prefer calmer names slightly (lower atr_pct)
    vol_pen = -min(0.15, feat.atr_pct * 2.0)
    return mom + trend + rsi_term + vol_pen


def _confidence_from_score(score: float) -> float:
    # Map score magnitude into [0.55, 0.95]
    return round(min(0.95, max(0.55, 0.55 + abs(score) * 2.5)), 3)


def rank_cross_section(
    features: dict[str, FeatureSnapshot],
    *,
    top_k: int = 3,
    min_confidence: float = 0.55,
    min_buy_score: float = 0.02,
    overbought_rsi: float = 80.0,
) -> list[MarketSignal]:
    """
    Emit top-K buy candidates by score plus overbought exit sells.

    Cross-sectional: ranks relative to the current feature universe.
    """
    signals: list[MarketSignal] = []

    # Sells first (risk-reducing)
    for sym, feat in features.items():
        if feat.rsi >= overbought_rsi:
            conf = min(0.9, 0.55 + (feat.rsi - overbought_rsi) / 40.0)
            if conf >= min_confidence:
                signals.append(
                    MarketSignal(
                        symbol=sym,
                        side=SignalSide.SELL,
                        confidence=round(conf, 3),
                        horizon="swing",
                        rationale=(
                            f"Overbought exit: RSI={feat.rsi:.1f}, "
                            f"ret_5d={feat.return_5d:.4f}"
                        ),
                        features=feat.as_dict(),
                        price_hint=feat.price,
                        tradable=True,
                    )
                )

    scored: list[tuple[float, FeatureSnapshot]] = []
    for feat in features.values():
        if feat.rsi >= overbought_rsi:
            continue
        s = score_features(feat)
        if s >= min_buy_score and feat.above_sma:
            scored.append((s, feat))
    scored.sort(key=lambda x: x[0], reverse=True)

    for s, feat in scored[:top_k]:
        conf = _confidence_from_score(s)
        if conf < min_confidence:
            continue
        signals.append(
            MarketSignal(
                symbol=feat.symbol,
                side=SignalSide.BUY,
                confidence=conf,
                horizon="swing",
                rationale=(
                    f"Ranked momentum: score={s:.3f}, "
                    f"ret_5d={feat.return_5d:.4f}, RSI={feat.rsi:.1f}, "
                    f"above_sma={feat.above_sma}"
                ),
                features={**feat.as_dict(), "score": round(s, 4)},
                price_hint=feat.price,
                tradable=True,
            )
        )

    return signals
