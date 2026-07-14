"""Account / portfolio snapshot models."""

from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, Field


class Position(BaseModel):
    symbol: str
    quantity: float
    average_cost: float = 0.0
    market_value: float = 0.0
    shares_available_for_sells: float | None = None
    unrealized_pnl: float = 0.0

    @property
    def sellable_qty(self) -> float:
        if self.shares_available_for_sells is not None:
            return self.shares_available_for_sells
        return self.quantity


class PortfolioSnapshot(BaseModel):
    equity: float
    cash: float
    buying_power: float
    positions: list[Position] = Field(default_factory=list)
    agentic_allowed: bool = False
    account_id: str | None = None
    as_of: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    day_trades_used: int = 0
    daily_pnl: float = 0.0

    def position_for(self, symbol: str) -> Position | None:
        sym = symbol.upper()
        for p in self.positions:
            if p.symbol.upper() == sym:
                return p
        return None

    @property
    def open_position_count(self) -> int:
        return sum(1 for p in self.positions if abs(p.quantity) > 1e-9)

    @property
    def gross_exposure(self) -> float:
        return sum(abs(p.market_value) for p in self.positions)
