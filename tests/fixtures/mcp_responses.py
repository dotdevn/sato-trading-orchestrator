"""Golden MCP-shaped JSON fixtures (no live calls)."""

PORTFOLIO_WRAPPED = {
    "data": {
        "equity": 10500.0,
        "cash": 5000.0,
        "buying_power": 5000.0,
        "agentic_allowed": True,
        "account_number": "agentic-1",
        "daily_pnl": -5.0,
    },
    "guide": "Portfolio snapshot",
}

POSITIONS_WRAPPED = {
    "data": {
        "results": [
            {
                "symbol": "AAPL",
                "quantity": 10,
                "shares_available_for_sells": 8,
                "average_buy_price": 180.0,
                "market_value": 1900.0,
                "unrealized_pnl": 100.0,
            }
        ]
    },
    "guide": "Positions",
}

QUOTES_WRAPPED = {
    "data": {
        "results": [
            {"symbol": "AAPL", "last_trade_price": "190.50"},
            {"symbol": "MSFT", "last_trade_price": "420.00"},
        ]
    },
    "guide": "Quotes",
}

PLACE_ORDER_WRAPPED = {
    "data": {
        "order": {
            "id": "ord-123",
            "symbol": "",
            "side": "buy",
            "quantity": "0.25",
            "state": "filled",
            "average_price": "190.50",
            "filled_quantity": "0.25",
        }
    },
    "guide": "Order placed; symbol may be empty — re-query orders",
}

REVIEW_OK_WRAPPED = {
    "data": {
        "ok": True,
        "approved": True,
        "estimated_notional": 47.625,
        "symbol": "AAPL",
        "side": "buy",
        "quantity": 0.25,
    },
    "guide": "Order review passed",
}

REVIEW_REJECT_WRAPPED = {
    "data": {
        "ok": False,
        "approved": False,
        "status": "rejected",
        "reject_reason": "Insufficient buying power",
    },
    "guide": "Order review blocked",
}

TECHNICALS_WRAPPED = {
    "data": {
        "symbol": "AAPL",
        "rsi": 55.0,
        "sma_10": 185.0,
        "return_1d": 0.01,
        "above_sma": True,
    },
    "guide": "Technicals",
}
