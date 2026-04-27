"""Unit tests for PaperBrokerAdapter."""

from __future__ import annotations

import pytest

from sato.brokers.paper import PaperBrokerAdapter
from sato.models.orders import OrderIntent, OrderSide, OrderStatus


@pytest.fixture
def broker() -> PaperBrokerAdapter:
    return PaperBrokerAdapter(
        starting_cash=10_000.0,
        quotes={"AAPL": 100.0, "MSFT": 200.0},
        persist_path=None,
    )


@pytest.mark.asyncio
async def test_buy_fill(broker: PaperBrokerAdapter) -> None:
    intent = OrderIntent(symbol="AAPL", side=OrderSide.BUY, quantity=2.0)
    result = await broker.place_order(intent)
    assert result.status == OrderStatus.FILLED
    assert result.filled_qty == 2.0
    assert result.avg_fill_price == 100.0
    snap = await broker.get_portfolio()
    assert snap.cash == 9800.0
    assert snap.position_for("AAPL") is not None


@pytest.mark.asyncio
async def test_idempotency_replay(broker: PaperBrokerAdapter) -> None:
    intent = OrderIntent(
        client_order_id="fixed-id-1",
        symbol="AAPL",
        side=OrderSide.BUY,
        quantity=1.0,
    )
    first = await broker.place_order(intent)
    second = await broker.place_order(intent)
    assert first.status == OrderStatus.FILLED
    assert second.status == OrderStatus.IDEMPOTENT_REPLAY
    snap = await broker.get_portfolio()
    # Only one fill deducted cash
    assert snap.cash == 9900.0


@pytest.mark.asyncio
async def test_insufficient_cash_reject(broker: PaperBrokerAdapter) -> None:
    intent = OrderIntent(symbol="AAPL", side=OrderSide.BUY, quantity=10_000)
    result = await broker.place_order(intent)
    assert result.status == OrderStatus.REJECTED


@pytest.mark.asyncio
async def test_sell_uses_available_for_sells(broker: PaperBrokerAdapter) -> None:
    await broker.place_order(
        OrderIntent(symbol="AAPL", side=OrderSide.BUY, quantity=5.0)
    )
    # Restrict sellable
    broker.positions["AAPL"].shares_available_for_sells = 2.0
    result = await broker.place_order(
        OrderIntent(symbol="AAPL", side=OrderSide.SELL, quantity=3.0)
    )
    assert result.status == OrderStatus.REJECTED

    ok = await broker.place_order(
        OrderIntent(symbol="AAPL", side=OrderSide.SELL, quantity=2.0)
    )
    assert ok.status == OrderStatus.FILLED


@pytest.mark.asyncio
async def test_unknown_symbol_reject(broker: PaperBrokerAdapter) -> None:
    result = await broker.place_order(
        OrderIntent(symbol="ZZZZ", side=OrderSide.BUY, quantity=1.0)
    )
    assert result.status == OrderStatus.REJECTED


@pytest.mark.asyncio
async def test_technicals_and_historicals(broker: PaperBrokerAdapter) -> None:
    hist = await broker.get_historicals("AAPL")
    assert len(hist) == 20
    tech = await broker.get_technicals("AAPL")
    assert "rsi" in tech
    assert "return_1d" in tech
