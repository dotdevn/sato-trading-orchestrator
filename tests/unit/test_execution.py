"""Tests for review-then-place execution path."""

from __future__ import annotations

import pytest

from sato.agents.execution import execute_approved
from sato.models.orders import OrderIntent, OrderResult, OrderSide, OrderStatus
from sato.models.risk import RiskDecision, RiskReasonCode


class FakeBroker:
    def __init__(self, review: dict | None = None, place_fail: bool = False) -> None:
        self.review = review if review is not None else {"ok": True}
        self.place_fail = place_fail
        self.review_calls: list[OrderIntent] = []
        self.place_calls: list[OrderIntent] = []

    async def review_order(self, intent: OrderIntent) -> dict:
        self.review_calls.append(intent)
        return self.review

    async def place_order(self, intent: OrderIntent) -> OrderResult:
        self.place_calls.append(intent)
        if self.place_fail:
            raise RuntimeError("place failed")
        return OrderResult(
            client_order_id=intent.client_order_id,
            broker_order_id="broker-1",
            symbol=intent.symbol,
            side=intent.side,
            quantity=intent.quantity,
            filled_qty=intent.quantity,
            avg_fill_price=intent.limit_price,
            status=OrderStatus.FILLED,
            message="ok",
        )


@pytest.mark.asyncio
async def test_execute_skips_place_when_review_rejects() -> None:
    broker = FakeBroker(review={"ok": False, "reject_reason": "no bp"})
    decision = RiskDecision(
        signal_id="s1",
        symbol="SPY",
        side="buy",
        approved=True,
        reason_codes=[RiskReasonCode.APPROVED],
        sized_qty=0.1,
        limit_price=500.0,
    )
    results = await execute_approved([decision], broker)  # type: ignore[arg-type]
    assert len(results) == 1
    assert results[0].status == OrderStatus.REJECTED
    assert "Review blocked" in results[0].message
    assert len(broker.review_calls) == 1
    assert len(broker.place_calls) == 0


@pytest.mark.asyncio
async def test_execute_places_after_ok_review() -> None:
    broker = FakeBroker(review={"ok": True})
    decision = RiskDecision(
        signal_id="s1",
        symbol="SPY",
        side="buy",
        approved=True,
        reason_codes=[RiskReasonCode.APPROVED],
        sized_qty=0.1,
        limit_price=500.0,
    )
    results = await execute_approved([decision], broker)  # type: ignore[arg-type]
    assert len(results) == 1
    assert results[0].status == OrderStatus.FILLED
    assert len(broker.review_calls) == 1
    assert len(broker.place_calls) == 1
