"""Paper trading broker — first-class default backend."""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sato.models.account import PortfolioSnapshot, Position
from sato.models.orders import OrderIntent, OrderResult, OrderSide, OrderStatus


# Static mock quotes for offline demos when no quote feed is set.
DEFAULT_QUOTES: dict[str, float] = {
    "SPY": 520.0,
    "QQQ": 450.0,
    "AAPL": 190.0,
    "MSFT": 420.0,
    "NVDA": 120.0,
}


class PaperBrokerAdapter:
    """In-memory paper broker with optional SQLite persistence and idempotency."""

    def __init__(
        self,
        *,
        starting_cash: float = 10_000.0,
        quotes: dict[str, float] | None = None,
        persist_path: str | Path | None = None,
        agentic_allowed: bool = False,
    ) -> None:
        self.starting_cash = starting_cash
        self.cash = starting_cash
        self.quotes: dict[str, float] = dict(quotes or DEFAULT_QUOTES)
        self.positions: dict[str, Position] = {}
        self.orders: list[OrderResult] = []
        self._idempotency: dict[str, OrderResult] = {}
        self.day_trades_used = 0
        self.daily_pnl = 0.0
        self.agentic_allowed = agentic_allowed
        self.account_id = "paper-account"
        self._persist_path = Path(persist_path) if persist_path else None
        self._round_trips_today: dict[str, int] = {}
        # symbol -> ISO date of most recent buy (for same-day round-trip detection)
        self._buy_dates: dict[str, str] = {}
        self._today = datetime.now(timezone.utc).date().isoformat()
        if self._persist_path:
            self._load()

    def set_quote(self, symbol: str, price: float) -> None:
        self.quotes[symbol.upper()] = price
        self._mark_to_market()

    def set_quotes(self, quotes: dict[str, float]) -> None:
        for sym, px in quotes.items():
            self.quotes[sym.upper()] = px
        self._mark_to_market()

    async def get_portfolio(self) -> PortfolioSnapshot:
        self._mark_to_market()
        equity = self.cash + sum(p.market_value for p in self.positions.values())
        return PortfolioSnapshot(
            equity=equity,
            cash=self.cash,
            buying_power=self.cash,
            positions=list(self.positions.values()),
            agentic_allowed=self.agentic_allowed,
            account_id=self.account_id,
            day_trades_used=self.day_trades_used,
            daily_pnl=self.daily_pnl,
        )

    async def get_positions(self) -> list[Position]:
        self._mark_to_market()
        return list(self.positions.values())

    async def get_quotes(self, symbols: list[str]) -> dict[str, float]:
        out: dict[str, float] = {}
        for s in symbols:
            sym = s.upper()
            if sym in self.quotes:
                out[sym] = self.quotes[sym]
        return out

    async def get_historicals(
        self,
        symbol: str,
        *,
        interval: str = "day",
        span: str = "month",
    ) -> list[dict[str, Any]]:
        sym = symbol.upper()
        px = self.quotes.get(sym, 100.0)
        # Construct closes ending at quote with mixed ups/downs → RSI ~55-65.
        # Pattern of daily returns (last day slightly positive for momentum).
        rets = [
            0.004, -0.002, 0.003, -0.001, 0.005,
            -0.003, 0.002, 0.001, -0.002, 0.004,
            -0.001, 0.003, -0.002, 0.002, 0.001,
            -0.001, 0.003, -0.002, 0.002, 0.003,
        ]
        # Back out start so final close == px
        closes = [1.0]
        for r in rets:
            closes.append(closes[-1] * (1.0 + r))
        scale = px / closes[-1]
        closes = [c * scale for c in closes[1:]]  # 20 bars

        bars: list[dict[str, Any]] = []
        for i, close in enumerate(closes):
            bars.append(
                {
                    "symbol": sym,
                    "close": round(close, 4),
                    "open": round(close * 0.999, 4),
                    "high": round(close * 1.004, 4),
                    "low": round(close * 0.996, 4),
                    "volume": 1_000_000 + i * 10_000,
                    "interval": interval,
                    "span": span,
                }
            )
        return bars

    async def get_technicals(
        self,
        symbol: str,
        *,
        indicators: list[str] | None = None,
    ) -> dict[str, Any]:
        from sato.research.features import compute_features

        hist = await self.get_historicals(symbol)
        feat = compute_features(symbol, hist)
        if feat is None:
            return {"symbol": symbol.upper()}
        wanted = set(
            indicators
            or [
                "rsi",
                "sma_10",
                "return_1d",
                "return_5d",
                "above_sma",
                "atr",
                "atr_pct",
                "realized_vol",
            ]
        )
        full = feat.as_dict()
        out: dict[str, Any] = {"symbol": symbol.upper()}
        for key in wanted:
            if key in full:
                out[key] = full[key]
        return out

    def same_day_round_trip_symbols(self) -> set[str]:
        """Symbols whose most recent buy was today (selling would be a day trade)."""
        return {sym for sym, d in self._buy_dates.items() if d == self._today}

    async def get_tradability(self, symbols: list[str]) -> dict[str, bool]:
        return {s.upper(): s.upper() in self.quotes for s in symbols}

    async def review_order(self, intent: OrderIntent) -> dict[str, Any]:
        price = intent.limit_price or self.quotes.get(intent.symbol.upper())
        notional = (price or 0.0) * intent.quantity
        return {
            "ok": price is not None and intent.quantity > 0,
            "estimated_notional": notional,
            "estimated_price": price,
            "symbol": intent.symbol.upper(),
            "side": intent.side.value,
            "quantity": intent.quantity,
        }

    async def place_order(self, intent: OrderIntent) -> OrderResult:
        # Idempotency short-circuit
        if intent.client_order_id in self._idempotency:
            prior = self._idempotency[intent.client_order_id]
            replay = prior.model_copy(
                update={
                    "status": OrderStatus.IDEMPOTENT_REPLAY,
                    "message": "Duplicate client_order_id — returning prior result",
                }
            )
            return replay

        sym = intent.symbol.upper()
        price = intent.limit_price or self.quotes.get(sym)
        if price is None or price <= 0:
            result = OrderResult(
                client_order_id=intent.client_order_id,
                symbol=sym,
                side=intent.side,
                quantity=intent.quantity,
                status=OrderStatus.REJECTED,
                message="Unknown or invalid price",
            )
            self._store_result(result)
            return result

        if intent.quantity <= 0 or math.isnan(intent.quantity):
            result = OrderResult(
                client_order_id=intent.client_order_id,
                symbol=sym,
                side=intent.side,
                quantity=intent.quantity,
                status=OrderStatus.REJECTED,
                message="Invalid quantity",
            )
            self._store_result(result)
            return result

        notional = price * intent.quantity

        if intent.side == OrderSide.BUY:
            if notional > self.cash + 1e-9:
                result = OrderResult(
                    client_order_id=intent.client_order_id,
                    symbol=sym,
                    side=intent.side,
                    quantity=intent.quantity,
                    status=OrderStatus.REJECTED,
                    message="Insufficient buying power",
                )
                self._store_result(result)
                return result
            self.cash -= notional
            existing = self.positions.get(sym)
            if existing:
                new_qty = existing.quantity + intent.quantity
                new_cost = (
                    (existing.average_cost * existing.quantity + price * intent.quantity)
                    / new_qty
                )
                existing.quantity = new_qty
                existing.average_cost = new_cost
                existing.shares_available_for_sells = new_qty
            else:
                self.positions[sym] = Position(
                    symbol=sym,
                    quantity=intent.quantity,
                    average_cost=price,
                    market_value=notional,
                    shares_available_for_sells=intent.quantity,
                )
            self._buy_dates[sym] = self._today
        else:
            pos = self.positions.get(sym)
            sellable = pos.sellable_qty if pos else 0.0
            if pos is None or intent.quantity > sellable + 1e-9:
                result = OrderResult(
                    client_order_id=intent.client_order_id,
                    symbol=sym,
                    side=intent.side,
                    quantity=intent.quantity,
                    status=OrderStatus.REJECTED,
                    message="Insufficient shares available for sells",
                )
                self._store_result(result)
                return result
            # Day-trade: sell after a same-calendar-day buy
            if self._buy_dates.get(sym) == self._today:
                self._round_trips_today[sym] = self._round_trips_today.get(sym, 0) + 1
                self.day_trades_used = sum(self._round_trips_today.values())
            pnl = (price - pos.average_cost) * intent.quantity
            self.daily_pnl += pnl
            self.cash += notional
            pos.quantity -= intent.quantity
            pos.shares_available_for_sells = pos.quantity
            if pos.quantity <= 1e-9:
                del self.positions[sym]
                self._buy_dates.pop(sym, None)

        self._mark_to_market()
        result = OrderResult(
            client_order_id=intent.client_order_id,
            broker_order_id=f"paper-{uuid4().hex[:12]}",
            symbol=sym,
            side=intent.side,
            quantity=intent.quantity,
            filled_qty=intent.quantity,
            avg_fill_price=price,
            status=OrderStatus.FILLED,
            message="Paper fill",
        )
        self._store_result(result)
        self._save()
        return result

    async def cancel_order(self, broker_order_id: str) -> OrderResult:
        for order in self.orders:
            if order.broker_order_id == broker_order_id:
                if order.status == OrderStatus.FILLED:
                    return order.model_copy(
                        update={
                            "status": OrderStatus.REJECTED,
                            "message": "Cannot cancel filled order",
                        }
                    )
                cancelled = order.model_copy(
                    update={"status": OrderStatus.CANCELLED, "message": "Cancelled"}
                )
                return cancelled
        return OrderResult(
            client_order_id="",
            broker_order_id=broker_order_id,
            symbol="",
            side=OrderSide.BUY,
            quantity=0,
            status=OrderStatus.REJECTED,
            message="Order not found",
        )

    async def get_orders(self, *, limit: int = 50) -> list[OrderResult]:
        return list(reversed(self.orders[-limit:]))

    def _store_result(self, result: OrderResult) -> None:
        self.orders.append(result)
        self._idempotency[result.client_order_id] = result

    def _mark_to_market(self) -> None:
        for sym, pos in self.positions.items():
            px = self.quotes.get(sym, pos.average_cost)
            pos.market_value = px * pos.quantity
            pos.unrealized_pnl = (px - pos.average_cost) * pos.quantity

    @staticmethod
    def _approx_rsi(closes: list[float], period: int = 14) -> float:
        from sato.research.features import wilder_rsi

        return wilder_rsi(closes, period=period)

    def _load(self) -> None:
        if not self._persist_path or not self._persist_path.exists():
            return
        conn = sqlite3.connect(self._persist_path)
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT)"
            )
            row = conn.execute(
                "SELECT value FROM state WHERE key = 'snapshot'"
            ).fetchone()
            if not row:
                return
            data = json.loads(row[0])
            self.cash = data["cash"]
            self.daily_pnl = data.get("daily_pnl", 0.0)
            self.day_trades_used = data.get("day_trades_used", 0)
            self.quotes.update(data.get("quotes", {}))
            self.positions = {
                k: Position.model_validate(v) for k, v in data.get("positions", {}).items()
            }
            self.orders = [OrderResult.model_validate(o) for o in data.get("orders", [])]
            self._idempotency = {o.client_order_id: o for o in self.orders}
            self._buy_dates = {
                str(k).upper(): str(v) for k, v in (data.get("buy_dates") or {}).items()
            }
            self._round_trips_today = {
                str(k).upper(): int(v)
                for k, v in (data.get("round_trips_today") or {}).items()
            }
        finally:
            conn.close()

    def _save(self) -> None:
        if not self._persist_path:
            return
        self._persist_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "cash": self.cash,
            "daily_pnl": self.daily_pnl,
            "day_trades_used": self.day_trades_used,
            "quotes": self.quotes,
            "positions": {k: v.model_dump(mode="json") for k, v in self.positions.items()},
            "orders": [o.model_dump(mode="json") for o in self.orders],
            "buy_dates": self._buy_dates,
            "round_trips_today": self._round_trips_today,
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        conn = sqlite3.connect(self._persist_path)
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT)"
            )
            conn.execute(
                "INSERT OR REPLACE INTO state (key, value) VALUES (?, ?)",
                ("snapshot", json.dumps(payload)),
            )
            conn.commit()
        finally:
            conn.close()
