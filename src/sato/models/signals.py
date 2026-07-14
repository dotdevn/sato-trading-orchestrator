"""Market signal models produced by the Research agent."""

from __future__ import annotations

from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class SignalSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class MarketSignal(BaseModel):
    """Structured research output — never includes sized quantity."""

    signal_id: str = Field(default_factory=lambda: str(uuid4()))
    symbol: str
    side: SignalSide
    confidence: float = Field(ge=0.0, le=1.0)
    horizon: str = "intraday"
    rationale: str = ""
    features: dict[str, Any] = Field(default_factory=dict)
    price_hint: float | None = Field(
        default=None,
        description="Last observed price used by risk sizing; not an order limit.",
    )
    tradable: bool = True
