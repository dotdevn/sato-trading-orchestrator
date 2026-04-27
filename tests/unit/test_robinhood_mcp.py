"""Tests for MCP unwrap and Robinhood adapter mapping (mocked)."""

from __future__ import annotations

import pytest

from sato.brokers.robinhood_mcp import (
    RobinhoodMCPAdapter,
    mcp_client_config,
    review_indicates_reject,
    unwrap_mcp,
)
from sato.config import Settings
from sato.models.orders import OrderIntent, OrderSide, OrderStatus
from fixtures.mcp_responses import (
    PLACE_ORDER_WRAPPED,
    PORTFOLIO_WRAPPED,
    POSITIONS_WRAPPED,
    QUOTES_WRAPPED,
    REVIEW_OK_WRAPPED,
    REVIEW_REJECT_WRAPPED,
)


def test_unwrap_mcp() -> None:
    assert unwrap_mcp(PORTFOLIO_WRAPPED)["equity"] == 10500.0
    assert unwrap_mcp({"plain": 1}) == {"plain": 1}
    assert unwrap_mcp("x") == "x"


class FakeTool:
    def __init__(self, name: str, response: object) -> None:
        self.name = name
        self._response = response
        self.calls: list[dict] = []

    async def ainvoke(self, arguments: dict) -> object:
        self.calls.append(arguments)
        return self._response


class FakeClient:
    def __init__(self, tools: dict[str, FakeTool]) -> None:
        self._tools = tools

    async def get_tools(self) -> list[FakeTool]:
        return list(self._tools.values())


def _live_settings(**kwargs: object) -> Settings:
    defaults: dict = {
        "execution_mode": "live",
        "allow_live_trading": True,
        "xai_api_key": "",
        "robinhood_mcp_access_token": "test-token",
        "robinhood_agentic_account_id": "agentic-6453",
    }
    defaults.update(kwargs)
    return Settings(**defaults)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_robinhood_adapter_portfolio_and_quotes() -> None:
    tools = {
        "get_portfolio": FakeTool("get_portfolio", PORTFOLIO_WRAPPED),
        "get_equity_positions": FakeTool("get_equity_positions", POSITIONS_WRAPPED),
        "get_equity_quotes": FakeTool("get_equity_quotes", QUOTES_WRAPPED),
    }
    adapter = RobinhoodMCPAdapter(settings=_live_settings(), client=FakeClient(tools))
    snap = await adapter.get_portfolio()
    assert snap.equity == 10500.0
    assert snap.agentic_allowed is True
    pos = snap.position_for("AAPL")
    assert pos is not None
    assert pos.shares_available_for_sells == 8

    quotes = await adapter.get_quotes(["AAPL", "MSFT"])
    assert quotes["AAPL"] == 190.50


@pytest.mark.asyncio
async def test_account_id_injected_on_scoped_tools() -> None:
    portfolio_tool = FakeTool("get_portfolio", PORTFOLIO_WRAPPED)
    positions_tool = FakeTool("get_equity_positions", POSITIONS_WRAPPED)
    place_tool = FakeTool("place_equity_order", PLACE_ORDER_WRAPPED)
    review_tool = FakeTool("review_equity_order", REVIEW_OK_WRAPPED)
    quotes_tool = FakeTool("get_equity_quotes", QUOTES_WRAPPED)
    tools = {
        "get_portfolio": portfolio_tool,
        "get_equity_positions": positions_tool,
        "place_equity_order": place_tool,
        "review_equity_order": review_tool,
        "get_equity_quotes": quotes_tool,
    }
    adapter = RobinhoodMCPAdapter(settings=_live_settings(), client=FakeClient(tools))
    await adapter.get_portfolio()
    assert portfolio_tool.calls[0]["account_number"] == "agentic-6453"
    assert positions_tool.calls[0]["account_number"] == "agentic-6453"

    intent = OrderIntent(
        client_order_id="cid-acct",
        symbol="AAPL",
        side=OrderSide.BUY,
        quantity=0.25,
        limit_price=190.5,
    )
    await adapter.review_order(intent)
    await adapter.place_order(intent)
    assert review_tool.calls[0]["account_number"] == "agentic-6453"
    assert place_tool.calls[0]["account_number"] == "agentic-6453"

    await adapter.get_quotes(["AAPL"])
    assert "account_number" not in quotes_tool.calls[0]
    assert "account_id" not in quotes_tool.calls[0]


@pytest.mark.asyncio
async def test_place_order_empty_symbol_and_idempotency() -> None:
    tools = {
        "place_equity_order": FakeTool("place_equity_order", PLACE_ORDER_WRAPPED),
    }
    adapter = RobinhoodMCPAdapter(settings=_live_settings(), client=FakeClient(tools))
    intent = OrderIntent(
        client_order_id="cid-1",
        symbol="AAPL",
        side=OrderSide.BUY,
        quantity=0.25,
        limit_price=190.5,
    )
    first = await adapter.place_order(intent)
    assert first.symbol == "AAPL"  # filled from intent when MCP returns empty
    assert first.status == OrderStatus.FILLED
    second = await adapter.place_order(intent)
    assert second.status == OrderStatus.IDEMPOTENT_REPLAY


def test_live_adapter_requires_double_flag() -> None:
    with pytest.raises(RuntimeError):
        RobinhoodMCPAdapter(
            settings=Settings(execution_mode="paper", allow_live_trading=False)
        )


def test_live_adapter_requires_token(tmp_path) -> None:
    # Injected client path must not open a browser; missing token fails fast.
    missing = tmp_path / "no-token.json"
    with pytest.raises(RuntimeError, match="ROBINHOOD_MCP_ACCESS_TOKEN"):
        RobinhoodMCPAdapter(
            settings=_live_settings(
                robinhood_mcp_access_token="",
                robinhood_token_path=str(missing),
            ),
            client=FakeClient({}),
        )


def test_live_adapter_uses_cached_token(tmp_path, monkeypatch) -> None:
    from sato.brokers import robinhood_mcp as rh

    token_file = tmp_path / "token.json"
    token_file.write_text('{"access_token": "cached-token"}', encoding="utf-8")
    adapter = RobinhoodMCPAdapter(
        settings=_live_settings(
            robinhood_mcp_access_token="",
            robinhood_token_path=str(token_file),
        ),
        client=FakeClient({}),
    )
    assert adapter.access_token == "cached-token"


def test_live_adapter_requires_account_id() -> None:
    with pytest.raises(RuntimeError, match="ROBINHOOD_AGENTIC_ACCOUNT_ID"):
        RobinhoodMCPAdapter(
            settings=_live_settings(robinhood_agentic_account_id="")
        )


def test_mcp_client_config_bearer_header() -> None:
    cfg = mcp_client_config(_live_settings())
    assert cfg["robinhood"]["headers"]["Authorization"] == "Bearer test-token"
    assert cfg["robinhood"]["transport"] == "streamable_http"


def test_settings_live_without_allow_raises() -> None:
    with pytest.raises(Exception):
        Settings(execution_mode="live", allow_live_trading=False)


def test_review_indicates_reject() -> None:
    assert review_indicates_reject({"ok": False}) is True
    assert review_indicates_reject({"ok": True}) is False
    assert review_indicates_reject({"status": "rejected"}) is True
    assert review_indicates_reject(unwrap_mcp(REVIEW_REJECT_WRAPPED)) is True
