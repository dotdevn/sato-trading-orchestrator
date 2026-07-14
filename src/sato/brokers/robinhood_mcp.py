"""Robinhood Trading MCP adapter — self-authenticating live path.

Auth resolution order:
1. ROBINHOOD_MCP_ACCESS_TOKEN from settings/.env
2. Cached token at ROBINHOOD_TOKEN_PATH (default ~/.sato/robinhood_token.json)
3. Interactive browser OAuth (dynamic client registration + PKCE), then cache

Runs without any host IDE MCP session.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse
from uuid import uuid4

import httpx

from sato.config import Settings
from sato.models.account import PortfolioSnapshot, Position
from sato.models.orders import OrderIntent, OrderResult, OrderSide, OrderStatus

logger = logging.getLogger(__name__)

# ====================== OAuth (Robinhood MCP) ======================
# MCP OAuth uses dynamic client registration so the localhost redirect is allowed.
REDIRECT_HOST = "127.0.0.1"
REDIRECT_PORT = 51963
REDIRECT_URI = f"http://{REDIRECT_HOST}:{REDIRECT_PORT}/callback"
AUTH_METADATA_URL = (
    "https://agent.robinhood.com/.well-known/oauth-authorization-server/mcp/trading"
)
RESOURCE = "https://agent.robinhood.com/mcp/trading"
DEFAULT_TOKEN_PATH = "~/.sato/robinhood_token.json"
DEFAULT_AUTH_URL = "https://robinhood.com/oauth"
DEFAULT_TOKEN_URL = "https://api.robinhood.com/oauth2/token/"
DEFAULT_REGISTER_URL = "https://agent.robinhood.com/oauth/trading/register"

READ_TOOLS = frozenset(
    {
        "get_portfolio",
        "get_equity_positions",
        "get_equity_quotes",
        "get_equity_historicals",
        "get_equity_fundamentals",
        "get_equity_technical_indicators",
        "get_equity_tradability",
        "search",
        "get_watchlists",
        "get_watchlist_items",
        "get_earnings_calendar",
        "get_accounts",
        "get_equity_orders",
    }
)

WRITE_TOOLS = frozenset(
    {
        "review_equity_order",
        "place_equity_order",
        "cancel_equity_order",
    }
)

ACCOUNT_SCOPED_TOOLS = frozenset(
    {
        "get_portfolio",
        "get_equity_positions",
        "get_equity_orders",
        "review_equity_order",
        "place_equity_order",
        "cancel_equity_order",
    }
)


def _as_float(value: Any, default: float = 0.0) -> float:
    """Coerce MCP numeric fields that may be str, number, or nested dict."""
    if value is None:
        return default
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    if isinstance(value, dict):
        for key in (
            "amount",
            "value",
            "buying_power",
            "unleveraged_buying_power",
            "cash",
            "equity",
            "price",
        ):
            if key in value:
                return _as_float(value.get(key), default)
    return default


def unwrap_mcp(payload: Any) -> Any:
    """Normalize Robinhood MCP payloads ({data,guide}, content text blocks, etc.)."""
    # Streamable HTTP / langchain sometimes returns content blocks:
    # [{"type":"text","text":"{...json...}"}]
    if isinstance(payload, list) and payload:
        texts: list[str] = []
        for item in payload:
            if isinstance(item, dict) and item.get("type") == "text" and "text" in item:
                texts.append(str(item["text"]))
        if texts:
            joined = texts[0] if len(texts) == 1 else "\n".join(texts)
            try:
                payload = json.loads(joined)
            except json.JSONDecodeError:
                payload = joined

    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return payload

    if isinstance(payload, dict):
        if "data" in payload:
            return payload["data"]
        return payload
    return payload


def mcp_client_config(settings: Settings, *, access_token: str | None = None) -> dict[str, Any]:
    """Build MultiServerMCPClient connection config (Bearer auth)."""
    token = (access_token if access_token is not None else settings.robinhood_mcp_access_token)
    return {
        "robinhood": {
            "url": settings.robinhood_mcp_url,
            "transport": "streamable_http",
            "headers": {
                "Authorization": f"Bearer {token}",
            },
        }
    }


def review_indicates_reject(review: dict[str, Any]) -> bool:
    """True when MCP review response blocks placing the order."""
    if not review:
        return False
    if review.get("ok") is False:
        return True
    status = str(
        review.get("status")
        or review.get("state")
        or review.get("result")
        or ""
    ).lower()
    if any(tok in status for tok in ("reject", "fail", "block", "deny", "error")):
        return True
    if review.get("approved") is False or review.get("can_place") is False:
        return True
    reason = str(
        review.get("reject_reason") or review.get("error") or review.get("message") or ""
    ).lower()
    if "reject" in reason or "insufficient" in reason or "not allowed" in reason:
        return True
    return False


def generate_pkce() -> tuple[str, str]:
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    return code_verifier, code_challenge


class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        query = parse_qs(urlparse(self.path).query)
        if "code" in query:
            self.server.auth_code = query["code"][0]  # type: ignore[attr-defined]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Authorization successful. You can close this tab.")
        elif "error" in query:
            self.server.auth_error = (  # type: ignore[attr-defined]
                query.get("error", ["unknown"])[0]
                + ": "
                + query.get("error_description", [""])[0]
            )
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b"Authorization failed. You can close this tab.")
        else:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b"Missing authorization code.")

    def log_message(self, format: str, *args: object) -> None:  # noqa: A003
        return


def _token_path(path: str | Path | None = None) -> Path:
    return Path(os.path.expanduser(str(path or DEFAULT_TOKEN_PATH)))


def save_token_blob(blob: dict[str, Any], path: str | Path | None = None) -> Path:
    token_path = _token_path(path)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(json.dumps(blob, indent=2), encoding="utf-8")
    try:
        os.chmod(token_path, 0o600)
    except OSError:
        pass
    return token_path


def save_token(token: str, path: str | Path | None = None) -> Path:
    """Backward-compatible helper — stores access_token only."""
    existing: dict[str, Any] = {}
    token_path = _token_path(path)
    if token_path.exists():
        try:
            loaded = json.loads(token_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            existing = {}
    existing["access_token"] = token
    return save_token_blob(existing, path)


def load_token_blob(path: str | Path | None = None) -> dict[str, Any]:
    token_path = _token_path(path)
    if not token_path.exists():
        return {}
    try:
        data = json.loads(token_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def load_token(path: str | Path | None = None) -> str | None:
    data = load_token_blob(path)
    token = data.get("access_token")
    return str(token).strip() if token else None


def fetch_oauth_metadata(http: httpx.Client) -> dict[str, str]:
    try:
        resp = http.get(AUTH_METADATA_URL, timeout=30.0)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        logger.warning("OAuth metadata fetch failed (%s); using defaults", exc)
        data = {}
    return {
        "authorization_endpoint": str(
            data.get("authorization_endpoint") or DEFAULT_AUTH_URL
        ),
        "token_endpoint": str(data.get("token_endpoint") or DEFAULT_TOKEN_URL),
        "registration_endpoint": str(
            data.get("registration_endpoint") or DEFAULT_REGISTER_URL
        ),
    }


def register_oauth_client(http: httpx.Client, registration_endpoint: str) -> str:
    """RFC 7591 dynamic client registration — required for localhost redirect."""
    resp = http.post(
        registration_endpoint,
        json={
            "redirect_uris": [REDIRECT_URI],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "client_name": "SATO Trading Orchestrator",
            "scope": "internal",
        },
        timeout=30.0,
    )
    data = resp.json()
    if resp.status_code >= 400 or "client_id" not in data:
        raise RuntimeError(f"OAuth client registration failed: {data}")
    return str(data["client_id"])


def perform_browser_oauth(token_path: str | Path | None = None) -> str:
    """
    Full MCP OAuth: register client → browser PKCE login → token exchange → cache.
    """
    with httpx.Client() as http:
        meta = fetch_oauth_metadata(http)
        cached = load_token_blob(token_path)
        client_id = str(cached.get("client_id") or "").strip()
        if not client_id:
            print("Registering OAuth client with Robinhood MCP...", flush=True)
            client_id = register_oauth_client(http, meta["registration_endpoint"])
            print(f"Registered client_id={client_id[:12]}…", flush=True)

        code_verifier, code_challenge = generate_pkce()
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "scope": "internal",
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "resource": RESOURCE,
            "state": secrets.token_urlsafe(16),
        }
        auth_url = f"{meta['authorization_endpoint']}?{urlencode(params)}"
        print("Opening browser for Robinhood login / consent...", flush=True)
        print(auth_url, flush=True)
        print(
            "After approving, Robinhood must redirect to "
            f"{REDIRECT_URI} — leave this terminal open.",
            flush=True,
        )
        webbrowser.open(auth_url)

        server = HTTPServer((REDIRECT_HOST, REDIRECT_PORT), _CallbackHandler)
        server.auth_code = None  # type: ignore[attr-defined]
        server.auth_error = None  # type: ignore[attr-defined]
        print("Waiting for authorization callback...", flush=True)
        while server.auth_code is None and server.auth_error is None:  # type: ignore[attr-defined]
            server.handle_request()
        if server.auth_error:  # type: ignore[attr-defined]
            server.server_close()
            raise RuntimeError(f"OAuth denied: {server.auth_error}")  # type: ignore[attr-defined]
        code = server.auth_code  # type: ignore[attr-defined]
        server.server_close()

        resp = http.post(
            meta["token_endpoint"],
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "client_id": client_id,
                "code_verifier": code_verifier,
                "resource": RESOURCE,
            },
            timeout=60.0,
        )
        data = resp.json()

    if "access_token" not in data:
        raise RuntimeError(f"Failed to get access token: {data}")

    blob = {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token"),
        "expires_in": data.get("expires_in"),
        "token_type": data.get("token_type", "Bearer"),
        "client_id": client_id,
        "resource": RESOURCE,
    }
    saved = save_token_blob(blob, token_path)
    print(f"OAuth successful. Token saved to {saved}", flush=True)
    return str(data["access_token"])


class RobinhoodMCPAdapter:
    """
    Live broker via langchain-mcp-adapters MultiServerMCPClient.

    Requires EXECUTION_MODE=live, ALLOW_LIVE_TRADING=true, and
    ROBINHOOD_AGENTIC_ACCOUNT_ID. Access token comes from env, local cache,
    or a one-time browser OAuth flow.
    """

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        if settings.execution_mode != "live" or not settings.allow_live_trading:
            raise RuntimeError(
                "RobinhoodMCPAdapter requires EXECUTION_MODE=live and "
                "ALLOW_LIVE_TRADING=true"
            )
        if not settings.robinhood_agentic_account_id.strip():
            raise RuntimeError(
                "RobinhoodMCPAdapter requires ROBINHOOD_AGENTIC_ACCOUNT_ID "
                "to scope live MCP calls to the Agentic Account"
            )

        self.settings = settings
        self._client = client
        self._tools: dict[str, Any] | None = None
        self._idempotency: dict[str, OrderResult] = {}
        self.access_token = self._resolve_access_token(client=client)

    def _resolve_access_token(self, *, client: Any | None) -> str:
        token = self.settings.robinhood_mcp_access_token.strip()
        if token:
            return token

        cached = load_token(self.settings.robinhood_token_path)
        if cached:
            logger.info("Loaded Robinhood MCP token from %s", self.settings.robinhood_token_path)
            return cached

        # Injected clients (unit tests) must not open a browser.
        if client is not None:
            raise RuntimeError(
                "ROBINHOOD_MCP_ACCESS_TOKEN required (or cached token at "
                f"{self.settings.robinhood_token_path})"
            )

        token = self._perform_oauth()
        return token

    def _perform_oauth(self) -> str:
        """Register (if needed), open browser, capture code, exchange + cache token."""
        return perform_browser_oauth(self.settings.robinhood_token_path)

    def _with_account(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Inject ROBINHOOD_AGENTIC_ACCOUNT_ID as account_number (MCP schema name)."""
        aid = self.settings.robinhood_agentic_account_id.strip()
        if not aid:
            raise RuntimeError("ROBINHOOD_AGENTIC_ACCOUNT_ID required for live MCP calls")
        # Live MCP tools use account_number (not account_id). additionalProperties=false.
        if arguments.get("account_number"):
            return arguments
        out = {k: v for k, v in arguments.items() if k != "account_id"}
        out["account_number"] = aid
        return out

    async def _ensure_client(self) -> Any:
        if self._client is not None:
            return self._client
        from langchain_mcp_adapters.client import MultiServerMCPClient

        self._client = MultiServerMCPClient(
            {
                "robinhood": {
                    "url": self.settings.robinhood_mcp_url,
                    "transport": "streamable_http",
                    "headers": {
                        "Authorization": f"Bearer {self.access_token}",
                    },
                }
            }
        )
        return self._client

    async def _get_tools(self) -> dict[str, Any]:
        if self._tools is not None:
            return self._tools
        client = await self._ensure_client()
        tools = await client.get_tools()
        self._tools = {t.name: t for t in tools}
        return self._tools

    async def _call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        account_scoped: bool | None = None,
    ) -> Any:
        scoped = (
            name in ACCOUNT_SCOPED_TOOLS if account_scoped is None else account_scoped
        )
        args = self._with_account(arguments) if scoped else arguments
        tools = await self._get_tools()
        if name not in tools:
            raise RuntimeError(f"MCP tool not available: {name}")
        tool = tools[name]
        raw = await tool.ainvoke(args)
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                return raw
        return unwrap_mcp(raw)

    async def get_accounts(self) -> Any:
        # get_accounts takes no account_number — list all accounts for this OAuth user.
        return await self._call_tool("get_accounts", {}, account_scoped=False)

    async def get_portfolio(self) -> PortfolioSnapshot:
        data = await self._call_tool("get_portfolio", self._with_account({}))
        if not isinstance(data, dict):
            data = {}
        positions_raw: Any = []
        try:
            positions_raw = await self._call_tool(
                "get_equity_positions", self._with_account({})
            )
        except Exception:
            logger.warning("get_equity_positions failed; continuing with empty positions")

        if isinstance(positions_raw, dict):
            positions_raw = (
                positions_raw.get("results")
                or positions_raw.get("positions")
                or positions_raw.get("equity_positions")
                or []
            )
        elif not isinstance(positions_raw, list):
            positions_raw = []
        positions = [
            self._map_position(p) for p in positions_raw if isinstance(p, dict)
        ]

        equity = _as_float(
            data.get("equity")
            or data.get("total_equity")
            or data.get("portfolio_equity")
            or data.get("total_value")
            or data.get("equity_value")
            or data.get("market_value")
        )
        cash = _as_float(
            data.get("cash")
            or data.get("cash_available")
            or data.get("buying_power")
        )
        buying_power = _as_float(
            data.get("buying_power")
            or data.get("buying_power_usd")
            or cash
        )
        # Portfolio payload may omit agentic_allowed — prefer settings account.
        agentic = bool(data.get("agentic_allowed", data.get("is_agentic", True)))
        if data.get("agentic_allowed") is None and data.get("is_agentic") is None:
            # Unknown from portfolio; assume true when targeting Agentic account id.
            agentic = True
        if not agentic:
            logger.warning(
                "Account agentic_allowed=false — live orders will likely fail"
            )
        account_id = str(
            data.get("account_number")
            or data.get("account_id")
            or data.get("id")
            or self.settings.robinhood_agentic_account_id
            or ""
        )
        return PortfolioSnapshot(
            equity=equity,
            cash=cash,
            buying_power=buying_power,
            positions=positions,
            agentic_allowed=agentic,
            account_id=account_id,
            daily_pnl=_as_float(
                data.get("daily_pnl")
                or data.get("equity_previous_close_delta")
                or data.get("total_return_today")
            ),
        )

    async def get_positions(self) -> list[Position]:
        snap = await self.get_portfolio()
        return snap.positions

    async def get_quotes(self, symbols: list[str]) -> dict[str, float]:
        data = await self._call_tool(
            "get_equity_quotes",
            {"symbols": symbols},
            account_scoped=False,
        )
        out: dict[str, float] = {}
        if not isinstance(data, (dict, list)):
            return out
        rows = (
            data
            if isinstance(data, list)
            else (
                data.get("results")
                or data.get("quotes")
                or data.get("instruments")
                or []
            )
        )
        if isinstance(data, dict) and not rows:
            for sym, val in data.items():
                if isinstance(val, dict):
                    px = (
                        val.get("last_trade_price")
                        or val.get("last_price")
                        or val.get("price")
                        or val.get("ask_price")
                        or val.get("mark_price")
                    )
                    if px is not None:
                        out[sym.upper()] = _as_float(px)
            return out
        for row in rows:
            if not isinstance(row, dict):
                continue
            # Live shape: {"quote": {...}, "close": {...}}
            quote = row.get("quote") if isinstance(row.get("quote"), dict) else row
            sym = str(
                quote.get("symbol") or row.get("symbol") or row.get("instrument") or ""
            ).upper()
            px = (
                quote.get("last_trade_price")
                or quote.get("last_non_reg_trade_price")
                or quote.get("last_price")
                or quote.get("price")
                or quote.get("ask_price")
                or quote.get("mark_price")
                or row.get("last_trade_price")
            )
            if sym and px is not None:
                out[sym] = _as_float(px)
        return out

    async def get_historicals(
        self,
        symbol: str,
        *,
        interval: str = "day",
        span: str = "month",
    ) -> list[dict[str, Any]]:
        data = await self._call_tool(
            "get_equity_historicals",
            {"symbol": symbol, "interval": interval, "span": span},
            account_scoped=False,
        )
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("historicals") or data.get("results") or []
        return []

    async def get_technicals(
        self,
        symbol: str,
        *,
        indicators: list[str] | None = None,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {"symbol": symbol}
        if indicators:
            args["indicators"] = indicators
        data = await self._call_tool(
            "get_equity_technical_indicators",
            args,
            account_scoped=False,
        )
        if isinstance(data, dict):
            data.setdefault("symbol", symbol.upper())
            return data
        return {"symbol": symbol.upper(), "raw": data}

    async def get_tradability(self, symbols: list[str]) -> dict[str, bool]:
        try:
            data = await self._call_tool(
                "get_equity_tradability",
                {"symbols": symbols},
                account_scoped=False,
            )
        except Exception:
            return {s.upper(): True for s in symbols}
        out: dict[str, bool] = {}
        if not isinstance(data, (dict, list)):
            return {s.upper(): True for s in symbols}
        rows = data if isinstance(data, list) else data.get("results") or []
        if isinstance(data, dict) and not rows:
            for sym, val in data.items():
                if isinstance(val, dict):
                    out[sym.upper()] = bool(
                        val.get("tradable", val.get("is_tradable", True))
                    )
                elif isinstance(val, bool):
                    out[sym.upper()] = val
            return out or {s.upper(): True for s in symbols}
        for row in rows:
            if not isinstance(row, dict):
                continue
            sym = str(row.get("symbol", "")).upper()
            out[sym] = bool(row.get("tradable", row.get("is_tradable", True)))
        return out

    async def review_order(self, intent: OrderIntent) -> dict[str, Any]:
        data = await self._call_tool(
            "review_equity_order",
            self._with_account(
                {
                    "symbol": intent.symbol,
                    "side": intent.side.value,
                    "quantity": str(intent.quantity),
                    "order_type": "limit" if intent.limit_price else "market",
                    "limit_price": str(intent.limit_price) if intent.limit_price else None,
                    "time_in_force": intent.time_in_force,
                }
            ),
        )
        return data if isinstance(data, dict) else {"raw": data}

    async def place_order(self, intent: OrderIntent) -> OrderResult:
        if intent.client_order_id in self._idempotency:
            prior = self._idempotency[intent.client_order_id]
            return prior.model_copy(
                update={
                    "status": OrderStatus.IDEMPOTENT_REPLAY,
                    "message": "Duplicate client_order_id",
                }
            )

        data = await self._call_tool(
            "place_equity_order",
            self._with_account(
                {
                    "symbol": intent.symbol,
                    "side": intent.side.value,
                    "quantity": str(intent.quantity),
                    "order_type": "limit" if intent.limit_price else "market",
                    "limit_price": str(intent.limit_price) if intent.limit_price else None,
                    "time_in_force": intent.time_in_force,
                    "client_order_id": intent.client_order_id,
                }
            ),
        )
        order = data.get("order", data) if isinstance(data, dict) else {}
        if not isinstance(order, dict):
            order = {}
        symbol = str(order.get("symbol") or intent.symbol).upper()
        if not symbol:
            symbol = intent.symbol.upper()
        broker_id = str(order.get("id") or order.get("order_id") or uuid4())
        status_raw = str(order.get("state") or order.get("status") or "filled").lower()
        status = OrderStatus.FILLED
        if "reject" in status_raw or "fail" in status_raw:
            status = OrderStatus.REJECTED
        elif "cancel" in status_raw:
            status = OrderStatus.CANCELLED
        elif (
            "pending" in status_raw
            or "queued" in status_raw
            or "unconfirmed" in status_raw
        ):
            status = OrderStatus.PENDING

        result = OrderResult(
            client_order_id=intent.client_order_id,
            broker_order_id=broker_id,
            symbol=symbol,
            side=intent.side,
            quantity=float(order.get("quantity") or intent.quantity),
            filled_qty=float(
                order.get("filled_quantity") or order.get("cumulative_quantity") or 0
            ),
            avg_fill_price=(
                float(order["average_price"])
                if order.get("average_price") is not None
                else intent.limit_price
            ),
            status=status,
            message=str(order.get("reject_reason") or "MCP place_equity_order"),
        )
        self._idempotency[intent.client_order_id] = result
        return result

    async def cancel_order(self, broker_order_id: str) -> OrderResult:
        data = await self._call_tool(
            "cancel_equity_order",
            self._with_account({"order_id": broker_order_id}),
        )
        order = data.get("order", data) if isinstance(data, dict) else {}
        if not isinstance(order, dict):
            order = {}
        return OrderResult(
            client_order_id=str(order.get("client_order_id") or ""),
            broker_order_id=broker_order_id,
            symbol=str(order.get("symbol") or ""),
            side=OrderSide(str(order.get("side", "buy")).lower())
            if order.get("side")
            else OrderSide.BUY,
            quantity=float(order.get("quantity") or 0),
            status=OrderStatus.CANCELLED,
            message="Cancelled via MCP",
        )

    async def get_orders(self, *, limit: int = 50) -> list[OrderResult]:
        data = await self._call_tool(
            "get_equity_orders",
            self._with_account({"limit": limit}),
        )
        rows = (
            data
            if isinstance(data, list)
            else (
                (data.get("results") or data.get("orders") or [])
                if isinstance(data, dict)
                else []
            )
        )
        results: list[OrderResult] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            side_raw = str(row.get("side", "buy")).lower()
            results.append(
                OrderResult(
                    client_order_id=str(
                        row.get("client_order_id") or row.get("id") or ""
                    ),
                    broker_order_id=str(row.get("id") or ""),
                    symbol=str(row.get("symbol") or ""),
                    side=OrderSide.BUY if side_raw == "buy" else OrderSide.SELL,
                    quantity=float(row.get("quantity") or 0),
                    filled_qty=float(row.get("filled_quantity") or 0),
                    avg_fill_price=(
                        float(row["average_price"])
                        if row.get("average_price") is not None
                        else None
                    ),
                    status=OrderStatus.FILLED,
                    message="from get_equity_orders",
                )
            )
        return results

    @staticmethod
    def _map_position(raw: dict[str, Any]) -> Position:
        qty = _as_float(raw.get("quantity") or raw.get("shares") or raw.get("qty"))
        sellable = raw.get("shares_available_for_sells")
        if sellable is None:
            sellable = raw.get("sellable_quantity")
        return Position(
            symbol=str(raw.get("symbol") or "").upper(),
            quantity=qty,
            average_cost=_as_float(
                raw.get("average_cost")
                or raw.get("average_buy_price")
                or raw.get("avg_cost")
            ),
            market_value=_as_float(
                raw.get("market_value") or raw.get("market_value_usd")
            ),
            shares_available_for_sells=(
                _as_float(sellable) if sellable is not None else qty
            ),
            unrealized_pnl=_as_float(
                raw.get("unrealized_pnl") or raw.get("unrealized_gain_loss")
            ),
        )
