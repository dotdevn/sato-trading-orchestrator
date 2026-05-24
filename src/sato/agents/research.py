"""Research agent — feature matrix + ranked rules, optional LLM overlay."""

from __future__ import annotations

import logging
from typing import Any

from sato.agents.prompts import RESEARCH_SYSTEM_PROMPT
from sato.brokers.base import BrokerAdapter
from sato.config import Settings
from sato.models.signals import MarketSignal
from sato.research.features import compute_features
from sato.research.signals import rank_cross_section

logger = logging.getLogger(__name__)


async def gather_features(
    broker: BrokerAdapter,
    watchlist: list[str],
    *,
    atr_lookback: int = 14,
) -> dict[str, Any]:
    """Fetch historicals and build FeatureSnapshot map for tradable symbols."""
    tradability = await broker.get_tradability(watchlist)
    quotes = await broker.get_quotes(watchlist)
    features = {}
    for symbol in watchlist:
        sym = symbol.upper()
        if not tradability.get(sym, False):
            continue
        bars = await broker.get_historicals(sym)
        feat = compute_features(sym, bars, atr_lookback=atr_lookback)
        if feat is None:
            continue
        # Prefer live quote when available
        px = quotes.get(sym)
        if px is not None and px > 0:
            from dataclasses import replace

            feat = replace(feat, price=float(px))
        features[sym] = feat
    return features


async def rule_based_momentum(
    broker: BrokerAdapter,
    watchlist: list[str],
    *,
    min_confidence: float = 0.55,
    top_k: int = 3,
    atr_lookback: int = 14,
) -> list[MarketSignal]:
    """
    Cross-sectional ranked momentum from OHLCV features.

    Offline-eval friendly and deterministic given the same bars.
    """
    features = await gather_features(broker, watchlist, atr_lookback=atr_lookback)
    return rank_cross_section(
        features,
        top_k=top_k,
        min_confidence=min_confidence,
    )


async def llm_research(
    broker: BrokerAdapter,
    watchlist: list[str],
    settings: Settings,
) -> list[MarketSignal]:
    """xAI Grok research with structured output over a feature matrix."""
    from langchain_openai import ChatOpenAI
    from pydantic import BaseModel, Field

    class SignalBatch(BaseModel):
        signals: list[MarketSignal] = Field(default_factory=list)

    features = await gather_features(
        broker, watchlist, atr_lookback=settings.atr_lookback
    )
    quotes = {sym: feat.price for sym, feat in features.items()}
    matrix_lines = []
    for sym, feat in features.items():
        matrix_lines.append(
            f"{sym}: price={feat.price:.4f} features={feat.as_dict()}"
        )
    market_context = "\n".join(matrix_lines) if matrix_lines else "(no features)"

    llm = ChatOpenAI(
        model=settings.xai_model,
        api_key=settings.xai_api_key,
        base_url=settings.xai_base_url,
        temperature=0.2,
    )
    structured = llm.with_structured_output(SignalBatch)
    prompt = (
        f"{RESEARCH_SYSTEM_PROMPT}\n\n"
        f"Watchlist: {', '.join(watchlist)}\n\n"
        f"Feature matrix (from historicals):\n{market_context}\n\n"
        "Return a SignalBatch of MarketSignals. Prefer fewer high-quality ideas. "
        "Copy relevant feature keys into each signal.features dict."
    )
    result = await structured.ainvoke(prompt)
    if isinstance(result, SignalBatch):
        allowed = {s.upper() for s in watchlist}
        cleaned: list[MarketSignal] = []
        for sig in result.signals:
            if sig.symbol.upper() not in allowed:
                continue
            if sig.price_hint is None:
                sig = sig.model_copy(
                    update={"price_hint": quotes.get(sig.symbol.upper())}
                )
            # Merge computed features when LLM omitted them
            feat = features.get(sig.symbol.upper())
            if feat and not sig.features:
                sig = sig.model_copy(update={"features": feat.as_dict()})
            cleaned.append(sig)
        return cleaned
    return []


async def run_research(
    broker: BrokerAdapter,
    watchlist: list[str],
    settings: Settings,
    *,
    force_rule_fallback: bool = False,
) -> tuple[list[MarketSignal], str]:
    """
    Returns (signals, source) where source is 'llm' or 'rule_fallback'.
    """
    min_conf = settings.min_confidence
    top_k = settings.research_top_k

    if force_rule_fallback or not settings.has_xai_key:
        signals = await rule_based_momentum(
            broker,
            watchlist,
            min_confidence=min_conf,
            top_k=top_k,
            atr_lookback=settings.atr_lookback,
        )
        return signals, "rule_fallback"

    try:
        signals = await llm_research(broker, watchlist, settings)
        if not signals:
            logger.warning("LLM returned no signals; using rule fallback")
            signals = await rule_based_momentum(
                broker,
                watchlist,
                min_confidence=min_conf,
                top_k=top_k,
                atr_lookback=settings.atr_lookback,
            )
            return signals, "rule_fallback"
        return signals, "llm"
    except Exception:
        logger.exception("LLM research failed; using rule fallback")
        signals = await rule_based_momentum(
            broker,
            watchlist,
            min_confidence=min_conf,
            top_k=top_k,
            atr_lookback=settings.atr_lookback,
        )
        return signals, "rule_fallback"
