"""Order intent and result models."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class OrderStatus(str, Enum):
    PENDING = "pending"
    FILLED = "filled"
    PARTIAL = "partial"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    IDEMPOTENT_REPLAY = "idempotent_replay"


class OrderIntent(BaseModel):
    client_order_id: str = Field(default_factory=lambda: str(uuid4()))
    symbol: str
    side: OrderSide
    quantity: float
    limit_price: float | None = None
    signal_id: str | None = None
    time_in_force: str = "gfd"


class OrderResult(BaseModel):
    client_order_id: str
    broker_order_id: str | None = None
    symbol: str
    side: OrderSide
    quantity: float
    filled_qty: float = 0.0
    avg_fill_price: float | None = None
    status: OrderStatus
    message: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
