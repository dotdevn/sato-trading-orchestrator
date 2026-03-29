"""Compile LangGraph StateGraph with Sqlite checkpointer."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from sato.brokers.base import BrokerAdapter
from sato.brokers.factory import create_broker
from sato.config import Settings, get_settings
from sato.graph.nodes import make_nodes
from sato.graph.routing import should_execute
from sato.models.state import GraphState
from sato.observability.logging import configure_langsmith, setup_logging


def _compile_graph(
    broker: BrokerAdapter,
    settings: Settings,
    checkpointer: Any | None,
) -> Any:
    nodes = make_nodes(broker, settings)
    graph = StateGraph(GraphState)
    graph.add_node("load_account", nodes["load_account"])
    graph.add_node("research", nodes["research"])
    graph.add_node("risk_gate", nodes["risk_gate"])
    graph.add_node("execute", nodes["execute"])
    graph.add_node("finalize", nodes["finalize"])

    graph.add_edge(START, "load_account")
    graph.add_edge("load_account", "research")
    graph.add_edge("research", "risk_gate")
    graph.add_conditional_edges(
        "risk_gate",
        should_execute,
        {"execute": "execute", "finalize": "finalize"},
    )
    graph.add_edge("execute", "finalize")
    graph.add_edge("finalize", END)

    if checkpointer is not None:
        return graph.compile(checkpointer=checkpointer)
    return graph.compile()


def build_graph(
    broker: BrokerAdapter | None = None,
    settings: Settings | None = None,
    *,
    use_checkpointer: bool = True,
) -> Any:
    """
    Compile graph with an in-memory checkpointer (safe for sync callers / tests).

    For durable Sqlite checkpoints with async invoke, use `run_once` which opens
    AsyncSqliteSaver for the duration of the run.
    """
    settings = settings or get_settings()
    setup_logging(settings.log_level)
    configure_langsmith(settings)
    broker = broker or create_broker(settings)
    checkpointer: Any | None = MemorySaver() if use_checkpointer else None
    return _compile_graph(broker, settings, checkpointer)


@asynccontextmanager
async def _async_checkpointer(settings: Settings) -> AsyncIterator[Any]:
    if settings.checkpoint_backend == "postgres":
        if not settings.checkpoint_postgres_uri:
            raise ValueError("CHECKPOINT_POSTGRES_URI required for postgres backend")
        try:
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            async with AsyncPostgresSaver.from_conn_string(
                settings.checkpoint_postgres_uri
            ) as saver:
                await saver.setup()
                yield saver
                return
        except Exception as exc:
            raise RuntimeError(
                "Postgres checkpointer unavailable; install sato[postgres] "
                "or use CHECKPOINT_BACKEND=sqlite"
            ) from exc

    path = Path(settings.checkpoint_sqlite_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
            await saver.setup()
            yield saver
            return
    except Exception as exc:
        # SQLite async checkpointer can fail in constrained envs; MemorySaver keeps demos running.
        import logging

        logging.getLogger(__name__).warning(
            "SQLite checkpointer unavailable (%s); falling back to MemorySaver",
            exc,
        )
        yield MemorySaver()


async def run_once(
    *,
    broker: BrokerAdapter | None = None,
    settings: Settings | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    setup_logging(settings.log_level)
    configure_langsmith(settings)
    if settings.execution_mode == "live" and not settings.allow_live_trading:
        raise RuntimeError("Live trading blocked by double-flag gate")

    broker = broker or create_broker(settings)
    tid = thread_id or f"sato-{uuid4().hex[:8]}"
    config = {"configurable": {"thread_id": tid}}
    initial: dict[str, Any] = {
        "run_id": str(uuid4()),
        "watchlist": settings.watchlist_symbols,
        "messages": [],
    }

    async with _async_checkpointer(settings) as checkpointer:
        app = _compile_graph(broker, settings, checkpointer)
        result = await app.ainvoke(initial, config=config)
        return result
