"""BrokerAdapter protocol — swappable paper vs live backends."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from sato.models.account import PortfolioSnapshot, Position
from sato.models.orders import OrderIntent, OrderResult


@runtime_checkable
class BrokerAdapter(Protocol):
    """Least-privilege broker surface used by graph nodes."""

    async def get_portfolio(self) -> PortfolioSnapshot: ...

    async def get_positions(self) -> list[Position]: ...

    async def get_quotes(self, symbols: list[str]) -> dict[str, float]: ...

    async def get_historicals(
        self,
        symbol: str,
        *,
        interval: str = "day",
        span: str = "month",
    ) -> list[dict[str, Any]]: ...

    async def get_technicals(
        self,
        symbol: str,
        *,
        indicators: list[str] | None = None,
    ) -> dict[str, Any]: ...

    async def get_tradability(self, symbols: list[str]) -> dict[str, bool]: ...

    async def review_order(self, intent: OrderIntent) -> dict[str, Any]: ...

    async def place_order(self, intent: OrderIntent) -> OrderResult: ...

    async def cancel_order(self, broker_order_id: str) -> OrderResult: ...

    async def get_orders(self, *, limit: int = 50) -> list[OrderResult]: ...
