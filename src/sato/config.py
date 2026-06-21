"""Application settings and micro risk defaults."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM (xAI Grok via OpenAI-compatible client)
    xai_api_key: str = ""
    xai_model: str = "grok-4.3"
    xai_base_url: str = "https://api.x.ai/v1"

    # Execution
    execution_mode: Literal["paper", "live"] = "paper"
    allow_live_trading: bool = False

    # Watchlist
    watchlist: str = "SPY,QQQ,AAPL,MSFT,NVDA"

    # Micro risk caps
    max_notional_per_trade_usd: float = 50.0
    max_position_pct: float = 0.05
    max_open_positions: int = 3
    max_daily_loss_usd: float = 25.0
    max_daily_loss_pct: float = 0.02
    max_gross_exposure_pct: float = 0.30
    pdt_equity_threshold_usd: float = 25_000.0
    max_day_trades: int = 3
    # Extra live guardrail (recommended); applied as min() with max_notional in live mode
    max_live_position_size: float = 50.0

    # Portfolio construction / vol targeting
    risk_per_trade_pct: float = 0.005
    atr_lookback: int = 14
    max_name_pct: float = 0.10
    max_pairwise_corr: float = 0.75
    min_confidence: float = 0.55
    circuit_persist_path: str = "./data/risk_state.json"
    research_top_k: int = 3

    # Paper broker
    paper_starting_cash: float = 10_000.0
    paper_persist_path: str = "./data/paper_broker.db"

    # Checkpointer
    checkpoint_backend: Literal["sqlite", "postgres"] = "sqlite"
    checkpoint_sqlite_path: str = "./data/sato_checkpoints.db"
    checkpoint_postgres_uri: str = ""

    # Robinhood MCP (live)
    # Token optional if cached at robinhood_token_path or obtained via browser OAuth.
    robinhood_mcp_url: str = "https://agent.robinhood.com/mcp/trading"
    robinhood_mcp_access_token: str = ""
    robinhood_agentic_account_id: str = ""
    robinhood_token_path: str = "~/.sato/robinhood_token.json"

    # LangSmith
    langchain_tracing_v2: bool = False
    langchain_api_key: str = ""
    langchain_project: str = "senior-trading-orchestrator"

    # Logging / dashboard
    log_level: str = "INFO"
    decision_log_path: str = "./data/decisions.jsonl"

    @field_validator("watchlist", mode="before")
    @classmethod
    def _normalize_watchlist(cls, v: object) -> object:
        if v is None:
            return ""
        if isinstance(v, (list, tuple)):
            return ",".join(str(x).strip().upper() for x in v if str(x).strip())
        if isinstance(v, str):
            parts = [p.strip().upper() for p in v.split(",") if p.strip()]
            return ",".join(parts)
        return v

    @model_validator(mode="after")
    def _live_requires_double_flag(self) -> Settings:
        if self.execution_mode == "live" and not self.allow_live_trading:
            raise ValueError(
                "Live mode requires ALLOW_LIVE_TRADING=true in addition to "
                "EXECUTION_MODE=live (double flag)."
            )
        return self

    @property
    def watchlist_symbols(self) -> list[str]:
        return [s.strip().upper() for s in self.watchlist.split(",") if s.strip()]

    @property
    def has_xai_key(self) -> bool:
        return bool(self.xai_api_key.strip())

    @property
    def has_mcp_token(self) -> bool:
        """True if env token is set, or a cached token file exists."""
        if self.robinhood_mcp_access_token.strip():
            return True
        from pathlib import Path

        return Path(self.robinhood_token_path).expanduser().exists()

    @property
    def has_agentic_account_id(self) -> bool:
        return bool(self.robinhood_agentic_account_id.strip())

    @property
    def has_langsmith(self) -> bool:
        return bool(self.langchain_api_key.strip()) and self.langchain_tracing_v2

    def is_live_trading_enabled(self) -> bool:
        """True only when both execution flags are set (double gate)."""
        return self.execution_mode == "live" and self.allow_live_trading

    def effective_max_notional(self) -> float:
        """In live mode, also bound by MAX_LIVE_POSITION_SIZE."""
        if self.is_live_trading_enabled():
            return min(self.max_notional_per_trade_usd, self.max_live_position_size)
        return self.max_notional_per_trade_usd

    def assert_safe_for_ci(self) -> None:
        """Fail fast if CI accidentally enables live trading."""
        if self.execution_mode == "live":
            raise RuntimeError(
                "Live execution mode is forbidden in automated/CI contexts. "
                "Use EXECUTION_MODE=paper and mock the broker."
            )


class RiskConfig(BaseSettings):
    """Subset of settings used by the deterministic risk gate."""

    model_config = SettingsConfigDict(extra="ignore")

    max_notional_per_trade_usd: float = 50.0
    max_position_pct: float = 0.05
    max_open_positions: int = 3
    max_daily_loss_usd: float = 25.0
    max_daily_loss_pct: float = 0.02
    max_gross_exposure_pct: float = 0.30
    pdt_equity_threshold_usd: float = 25_000.0
    max_day_trades: int = 3
    risk_per_trade_pct: float = 0.005
    atr_lookback: int = 14
    max_name_pct: float = 0.10
    max_pairwise_corr: float = 0.75
    allowed_sides: tuple[str, ...] = ("buy", "sell")

    @classmethod
    def from_settings(cls, settings: Settings) -> RiskConfig:
        return cls(
            max_notional_per_trade_usd=settings.effective_max_notional(),
            max_position_pct=settings.max_position_pct,
            max_open_positions=settings.max_open_positions,
            max_daily_loss_usd=settings.max_daily_loss_usd,
            max_daily_loss_pct=settings.max_daily_loss_pct,
            max_gross_exposure_pct=settings.max_gross_exposure_pct,
            pdt_equity_threshold_usd=settings.pdt_equity_threshold_usd,
            max_day_trades=settings.max_day_trades,
            risk_per_trade_pct=settings.risk_per_trade_pct,
            atr_lookback=settings.atr_lookback,
            max_name_pct=settings.max_name_pct,
            max_pairwise_corr=settings.max_pairwise_corr,
        )


def is_live_trading_enabled(settings: Settings | None = None) -> bool:
    """Module-level helper matching the recommended env double-flag pattern."""
    return (settings or get_settings()).is_live_trading_enabled()


@lru_cache
def get_settings() -> Settings:
    return Settings()
