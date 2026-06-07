"""Streamlit dashboard for SATO decisions and paper portfolio."""

from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from sato.config import get_settings


def _load_decisions(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def main() -> None:
    st.set_page_config(page_title="SATO Dashboard", layout="wide")
    settings = get_settings()

    st.title("SATO — Senior Agentic Trading Orchestrator")

    live = settings.is_live_trading_enabled()
    badge = "LIVE" if live else "PAPER"
    color = "red" if live else "green"

    if live:
        st.error(
            "LIVE TRADING ENABLED — real capital at risk. "
            f"Effective max notional ${settings.effective_max_notional():.2f}. "
            "Set EXECUTION_MODE=paper or ALLOW_LIVE_TRADING=false to disable."
        )
    else:
        st.success("PAPER mode — no real orders. Safe default.")

    st.markdown(
        f"**Mode:** :{color}[**{badge}**] &nbsp;|&nbsp; "
        f"Watchlist: `{', '.join(settings.watchlist_symbols)}` &nbsp;|&nbsp; "
        f"Max notional: `${settings.effective_max_notional()}` &nbsp;|&nbsp; "
        f"LangSmith: `{'on' if settings.has_langsmith else 'off'}`"
    )

    decisions = _load_decisions(Path(settings.decision_log_path))
    latest = decisions[-1] if decisions else None

    col1, col2, col3, col4 = st.columns(4)
    if latest:
        metrics = latest.get("metrics") or {}
        col1.metric("Signals", metrics.get("signals_generated", len(latest.get("signals") or [])))
        col2.metric("Approvals", metrics.get("approvals", 0))
        col3.metric("Rejects", metrics.get("rejects", 0))
        col4.metric("Orders", metrics.get("orders_placed", 0))
        st.caption(
            f"Last run: `{latest.get('run_id')}` · "
            f"research=`{latest.get('research_source')}` · "
            f"circuit_open=`{latest.get('circuit_open')}` · "
            f"daily_pnl=`{latest.get('daily_pnl')}`"
        )
    else:
        st.info("No decision log yet. Run `sato paper-demo` first.")

    st.subheader("Account snapshot (latest run)")
    if latest and latest.get("account"):
        acct = latest["account"]
        c1, c2, c3 = st.columns(3)
        c1.metric("Equity", f"${acct.get('equity', 0):,.2f}")
        c2.metric("Cash", f"${acct.get('cash', 0):,.2f}")
        c3.metric("Buying power", f"${acct.get('buying_power', 0):,.2f}")
        positions = acct.get("positions") or []
        if positions:
            st.dataframe(positions, use_container_width=True)
        else:
            st.write("No open positions.")
    else:
        # Live paper broker read if available
        try:
            import asyncio
            from sato.brokers.paper import PaperBrokerAdapter

            broker = PaperBrokerAdapter(
                starting_cash=settings.paper_starting_cash,
                persist_path=settings.paper_persist_path or None,
            )
            snap = asyncio.run(broker.get_portfolio())
            st.json(snap.model_dump(mode="json"))
        except Exception as exc:
            st.write(f"Could not load paper portfolio: {exc}")

    st.subheader("Risk decisions (latest)")
    if latest:
        st.dataframe(latest.get("risk_decisions") or [], use_container_width=True)
        rejects = [
            d for d in (latest.get("risk_decisions") or []) if not d.get("approved")
        ]
        if rejects:
            with st.expander("Reject reasons"):
                for d in rejects:
                    st.write(
                        f"**{d.get('symbol')}** — {', '.join(d.get('reason_codes') or [])}"
                    )

    st.subheader("Orders (latest)")
    if latest:
        st.dataframe(latest.get("order_results") or [], use_container_width=True)

    st.subheader("Offline backtest (last run)")
    bt_path = Path("./data/backtest_last.json")
    if bt_path.exists():
        try:
            bt = json.loads(bt_path.read_text(encoding="utf-8"))
            metrics = bt.get("metrics") or {}
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Sharpe", f"{metrics.get('sharpe', 0):.2f}")
            c2.metric("Max DD", f"{metrics.get('max_drawdown', 0):.2%}")
            c3.metric("Hit rate", f"{metrics.get('hit_rate', 0):.2f}")
            c4.metric("Trades", metrics.get("n_trades", 0))
            curve = bt.get("equity_curve") or []
            if curve:
                st.line_chart({"equity": curve})
            st.caption("Hygiene metrics from `sato backtest` — not marketed alpha.")
        except json.JSONDecodeError:
            st.write("Could not parse backtest artifact.")
    else:
        st.caption("No backtest artifact yet. Run `sato backtest`.")

    st.subheader("Run history")
    if decisions:
        summary = [
            {
                "ts": d.get("ts"),
                "run_id": d.get("run_id"),
                "source": d.get("research_source"),
                "signals": len(d.get("signals") or []),
                "approvals": sum(
                    1 for x in (d.get("risk_decisions") or []) if x.get("approved")
                ),
                "orders": len(d.get("order_results") or []),
                "circuit": d.get("circuit_open"),
            }
            for d in reversed(decisions[-50:])
        ]
        st.dataframe(summary, use_container_width=True)

    st.divider()
    st.caption(
        "Safety: risk gate is pure Python · live requires EXECUTION_MODE=live + "
        "ALLOW_LIVE_TRADING=true · LLM never sizes orders."
    )


if __name__ == "__main__":
    main()
