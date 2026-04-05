"""Research agent — LLM with rule-based momentum fallback."""

from __future__ import annotations

import logging
from typing import Any

from sato.agents.prompts import RESEARCH_SYSTEM_PROMPT
from sato.brokers.base import BrokerAdapter
from sato.config import Settings
from sato.models.signals import MarketSignal, SignalSide

logger = logging.getLogger(__name__)


async def rule_based_momentum(
    broker: BrokerAdapter,
    watchlist: list[str],
    *,
    min_confidence: float = 0.55,
) -> list[MarketSignal]:
    """
    Deterministic momentum scorer so paper demos never hard-fail without an LLM key.

    Heuristic: buy if return_1d > 0, above SMA, RSI in (40, 70); sell if held and RSI > 70
    is handled by caller with positions — here we only emit buy candidates by default,
    plus sell if RSI > 75 (overbought mean-reversion exit signal).
    """
    signals: list[MarketSignal] = []
    tradability = await broker.get_tradability(watchlist)
    quotes = await broker.get_quotes(watchlist)

    for symbol in watchlist:
        sym = symbol.upper()
        tradable = tradability.get(sym, False)
        price = quotes.get(sym)
        tech = await broker.get_technicals(sym)
        rsi = float(tech.get("rsi", 50.0))
        ret_1d = float(tech.get("return_1d", 0.0))
        above_sma = bool(tech.get("above_sma", False))
        features = {
            "rsi": rsi,
            "return_1d": ret_1d,
            "above_sma": above_sma,
            "sma_10": tech.get("sma_10"),
        }

        if not tradable or price is None:
            continue

        if ret_1d > 0.001 and above_sma and 30.0 <= rsi <= 75.0:
            conf = min(0.95, 0.55 + abs(ret_1d) * 15 + (0.1 if above_sma else 0.0))
            if conf >= min_confidence:
                signals.append(
                    MarketSignal(
                        symbol=sym,
                        side=SignalSide.BUY,
                        confidence=round(conf, 3),
                        horizon="swing",
                        rationale=(
                            f"Rule momentum: ret_1d={ret_1d:.4f}, RSI={rsi:.1f}, above_sma={above_sma}"
                        ),
                        features=features,
                        price_hint=price,
                        tradable=True,
                    )
                )
        elif rsi >= 80.0:
            conf = min(0.9, 0.55 + (rsi - 78.0) / 50.0)
            signals.append(
                MarketSignal(
                    symbol=sym,
                    side=SignalSide.SELL,
                    confidence=round(conf, 3),
                    horizon="swing",
                    rationale=f"Rule overbought exit: RSI={rsi:.1f}",
                    features=features,
                    price_hint=price,
                    tradable=True,
                )
            )

    return signals


async def llm_research(
    broker: BrokerAdapter,
    watchlist: list[str],
    settings: Settings,
) -> list[MarketSignal]:
    """xAI Grok research with structured output. Falls back on failure."""
    from langchain_openai import ChatOpenAI
    from pydantic import BaseModel, Field

    class SignalBatch(BaseModel):
        signals: list[MarketSignal] = Field(default_factory=list)

    # Gather market context via adapter (read-only)
    context_parts: list[str] = []
    quotes = await broker.get_quotes(watchlist)
    for sym in watchlist:
        tech = await broker.get_technicals(sym)
        context_parts.append(
            f"{sym}: quote={quotes.get(sym)}, technicals={tech}"
        )
    market_context = "\n".join(context_parts)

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
        f"Market data:\n{market_context}\n\n"
        "Return a SignalBatch of MarketSignals."
    )
    result = await structured.ainvoke(prompt)
    if isinstance(result, SignalBatch):
        # Enforce watchlist + price hints
        allowed = {s.upper() for s in watchlist}
        cleaned: list[MarketSignal] = []
        for sig in result.signals:
            if sig.symbol.upper() not in allowed:
                continue
            if sig.price_hint is None:
                sig = sig.model_copy(update={"price_hint": quotes.get(sig.symbol.upper())})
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
    if force_rule_fallback or not settings.has_xai_key:
        signals = await rule_based_momentum(broker, watchlist)
        return signals, "rule_fallback"

    try:
        signals = await llm_research(broker, watchlist, settings)
        if not signals:
            logger.warning("LLM returned no signals; using rule fallback")
            signals = await rule_based_momentum(broker, watchlist)
            return signals, "rule_fallback"
        return signals, "llm"
    except Exception:
        logger.exception("LLM research failed; using rule fallback")
        signals = await rule_based_momentum(broker, watchlist)
        return signals, "rule_fallback"
