"""Execution path — review then place with UUID idempotency."""

from __future__ import annotations

import logging
from uuid import uuid4

from sato.brokers.base import BrokerAdapter
from sato.brokers.robinhood_mcp import review_indicates_reject
from sato.models.orders import OrderIntent, OrderResult, OrderSide, OrderStatus
from sato.models.risk import RiskDecision

logger = logging.getLogger(__name__)


async def execute_approved(
    decisions: list[RiskDecision],
    broker: BrokerAdapter,
    *,
    idempotency_store: dict[str, OrderResult] | None = None,
) -> list[OrderResult]:
    """
    Place orders for approved decisions only.

    Flow: build intent → broker.review_order → broker.place_order.
    Intentional hardening: code places orders via BrokerAdapter;
    the LLM never receives raw place_equity_order tools.
    """
    store = idempotency_store if idempotency_store is not None else {}
    results: list[OrderResult] = []

    for decision in decisions:
        if not decision.approved or decision.sized_qty <= 0:
            continue

        client_order_id = str(uuid4())
        if client_order_id in store:
            results.append(store[client_order_id])
            continue

        intent = OrderIntent(
            client_order_id=client_order_id,
            symbol=decision.symbol,
            side=OrderSide(decision.side),
            quantity=decision.sized_qty,
            limit_price=decision.limit_price,
            signal_id=decision.signal_id,
        )
        store[client_order_id] = OrderResult(
            client_order_id=client_order_id,
            symbol=decision.symbol,
            side=OrderSide(decision.side),
            quantity=decision.sized_qty,
            status=OrderStatus.PENDING,
            message="Submitting",
        )

        try:
            review = await broker.review_order(intent)
            if isinstance(review, dict) and review_indicates_reject(review):
                reason = str(
                    review.get("reject_reason")
                    or review.get("error")
                    or review.get("message")
                    or "review_equity_order rejected"
                )
                result = OrderResult(
                    client_order_id=client_order_id,
                    symbol=decision.symbol,
                    side=OrderSide(decision.side),
                    quantity=decision.sized_qty,
                    status=OrderStatus.REJECTED,
                    message=f"Review blocked: {reason}",
                )
            else:
                result = await broker.place_order(intent)
        except Exception as exc:
            logger.exception("Order placement failed for %s", decision.symbol)
            result = OrderResult(
                client_order_id=client_order_id,
                symbol=decision.symbol,
                side=OrderSide(decision.side),
                quantity=decision.sized_qty,
                status=OrderStatus.REJECTED,
                message=str(exc),
            )

        store[client_order_id] = result
        results.append(result)

    return results
