"""SATO CLI — `sato run`, `sato paper-demo`, `sato backtest`, `sato dashboard`."""

from __future__ import annotations

import asyncio
import json
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

app = typer.Typer(name="sato", help="Senior Agentic Trading Orchestrator", no_args_is_help=True)
console = Console()


def _redact_id(value: str) -> str:
    """Never print full brokerage account ids (screenshots / shared logs)."""
    return "(set)" if (value or "").strip() else "(not set)"


@app.command()
def run(
    mode: str = typer.Option("paper", "--mode", help="paper | live"),
    force_rules: bool = typer.Option(
        False, "--force-rules", help="Skip LLM; use rule-based research"
    ),
    thread_id: Optional[str] = typer.Option(None, "--thread-id"),
) -> None:
    """Run one Research → Risk → Execution cycle."""
    from sato.config import Settings, get_settings
    from sato.graph.builder import run_once
    from sato.brokers.factory import create_broker

    # Clear cached settings so .env edits are picked up
    get_settings.cache_clear()

    if mode == "live":
        settings = Settings()
        if not settings.is_live_trading_enabled():
            console.print(
                "[red]Live mode requires EXECUTION_MODE=live and ALLOW_LIVE_TRADING=true[/red]"
            )
            raise typer.Exit(1)
        console.print(
            "[bold red]LIVE TRADING ENABLED[/bold red] — real capital at risk. "
            f"Max notional ${settings.effective_max_notional():.2f}"
        )
    else:
        # Force paper for this run even if .env says live
        settings = Settings(execution_mode="paper", allow_live_trading=False)
        console.print("[green]Running in PAPER mode[/green]")

    broker = create_broker(settings)

    async def _run() -> dict:
        if force_rules:
            settings.xai_api_key = ""
        return await run_once(broker=broker, settings=settings, thread_id=thread_id)

    result = asyncio.run(_run())
    _print_result(result)


@app.command("paper-demo")
def paper_demo() -> None:
    """Zero-config paper demo using rule-based research and mock quotes."""
    from sato.brokers.paper import PaperBrokerAdapter
    from sato.config import Settings
    from sato.graph.builder import run_once

    settings = Settings(
        execution_mode="paper",
        allow_live_trading=False,
        xai_api_key="",
        decision_log_path="./data/decisions.jsonl",
        paper_persist_path="",
        checkpoint_sqlite_path="./data/sato_checkpoints.db",
    )
    broker = PaperBrokerAdapter(starting_cash=settings.paper_starting_cash)
    result = asyncio.run(run_once(broker=broker, settings=settings, thread_id="paper-demo"))
    _print_result(result)
    console.print("[green]Decision log:[/green] ./data/decisions.jsonl")
    console.print("Open dashboard: [cyan]sato dashboard[/cyan]")


@app.command()
def dashboard(
    port: int = typer.Option(8501, "--port"),
) -> None:
    """Launch the Streamlit dashboard."""
    import subprocess
    import sys
    from pathlib import Path

    app_path = Path(__file__).resolve().parent / "dashboard" / "app.py"
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(app_path),
        "--server.port",
        str(port),
    ]
    console.print(f"Starting dashboard on http://localhost:{port}")
    subprocess.run(cmd, check=False)


@app.command()
def status() -> None:
    """Show current config (secrets redacted)."""
    from sato.config import get_settings

    get_settings.cache_clear()
    s = get_settings()
    if s.is_live_trading_enabled():
        console.print("[bold red]LIVE TRADING ENABLED[/bold red]")
    else:
        console.print("[green]PAPER mode (safe default)[/green]")

    table = Table(title="SATO Config")
    table.add_column("Key")
    table.add_column("Value")
    table.add_row("execution_mode", s.execution_mode)
    table.add_row("allow_live_trading", str(s.allow_live_trading))
    table.add_row("live_enabled", str(s.is_live_trading_enabled()))
    table.add_row("watchlist", ", ".join(s.watchlist_symbols))
    table.add_row("max_notional", str(s.max_notional_per_trade_usd))
    table.add_row("max_live_position_size", str(s.max_live_position_size))
    table.add_row("effective_max_notional", str(s.effective_max_notional()))
    table.add_row("risk_per_trade_pct", str(s.risk_per_trade_pct))
    table.add_row("max_name_pct", str(s.max_name_pct))
    table.add_row("max_pairwise_corr", str(s.max_pairwise_corr))
    table.add_row("min_confidence", str(s.min_confidence))
    table.add_row("xai_model", s.xai_model)
    table.add_row("has_xai_key", str(s.has_xai_key))
    table.add_row("has_mcp_token", str(s.has_mcp_token))
    table.add_row("token_path", s.robinhood_token_path)
    table.add_row(
        "agentic_account_id",
        _redact_id(s.robinhood_agentic_account_id),
    )
    table.add_row("has_agentic_account_id", str(s.has_agentic_account_id))
    table.add_row("langsmith", str(s.has_langsmith))
    table.add_row("langsmith_project", s.langchain_project)
    console.print(table)


@app.command()
def backtest(
    days: int = typer.Option(252, "--days", help="Trading days of synthetic history"),
    seed: int = typer.Option(42, "--seed"),
    out: str = typer.Option("./data/backtest_last.json", "--out"),
) -> None:
    """Offline signal hygiene backtest (fixture / seeded walks — not live alpha)."""
    from sato.config import get_settings
    from sato.research.backtest import run_backtest

    get_settings.cache_clear()
    s = get_settings()
    result = run_backtest(
        symbols=s.watchlist_symbols,
        days=days,
        seed=seed,
        starting_cash=s.paper_starting_cash,
        top_k=s.research_top_k,
        min_confidence=s.min_confidence,
        atr_lookback=s.atr_lookback,
    )
    result.write_json(out)
    m = result.metrics
    console.print("[bold]Offline backtest[/bold] (hygiene only — not marketed returns)")
    table = Table(title="Metrics")
    table.add_column("Metric")
    table.add_column("Value")
    table.add_row("total_return", f"{m.total_return:.4%}")
    table.add_row("sharpe", f"{m.sharpe:.3f}")
    table.add_row("max_drawdown", f"{m.max_drawdown:.4%}")
    table.add_row("hit_rate", f"{m.hit_rate:.3f}")
    table.add_row("turnover", f"{m.turnover:.3f}")
    table.add_row("avg_holding_days", f"{m.avg_holding_days:.2f}")
    table.add_row("n_trades", str(m.n_trades))
    table.add_row("n_days", str(m.n_days))
    console.print(table)
    console.print(f"Wrote [cyan]{out}[/cyan]")


@app.command("risk-reset")
def risk_reset() -> None:
    """Clear persisted circuit halt so trading can resume."""
    from sato.config import get_settings
    from sato.risk.state import clear_risk_state

    get_settings.cache_clear()
    s = get_settings()
    clear_risk_state(s.circuit_persist_path)
    console.print(f"[green]Cleared risk halt at[/green] {s.circuit_persist_path}")


def _print_result(result: dict) -> None:
    console.print(f"[bold]run_id[/bold]: {result.get('run_id')}")
    console.print(f"[bold]research_source[/bold]: {result.get('research_source')}")
    console.print(f"[bold]circuit_open[/bold]: {result.get('circuit_open')}")

    signals = result.get("signals") or []
    decisions = result.get("risk_decisions") or []
    orders = result.get("order_results") or []

    t = Table(title="Signals")
    t.add_column("Symbol")
    t.add_column("Side")
    t.add_column("Conf")
    t.add_column("Rationale")
    for s in signals:
        t.add_row(
            s.get("symbol", ""),
            s.get("side", ""),
            str(s.get("confidence", "")),
            (s.get("rationale") or "")[:60],
        )
    console.print(t)

    t2 = Table(title="Risk Decisions")
    t2.add_column("Symbol")
    t2.add_column("Approved")
    t2.add_column("Qty")
    t2.add_column("Reasons")
    for d in decisions:
        t2.add_row(
            d.get("symbol", ""),
            str(d.get("approved")),
            str(d.get("sized_qty")),
            ",".join(d.get("reason_codes") or []),
        )
    console.print(t2)

    if orders:
        t3 = Table(title="Orders")
        t3.add_column("Symbol")
        t3.add_column("Side")
        t3.add_column("Qty")
        t3.add_column("Status")
        t3.add_column("Fill Px")
        for o in orders:
            t3.add_row(
                o.get("symbol", ""),
                o.get("side", ""),
                str(o.get("quantity")),
                o.get("status", ""),
                str(o.get("avg_fill_price")),
            )
        console.print(t3)
    else:
        console.print("[yellow]No orders placed[/yellow]")


if __name__ == "__main__":
    app()
