# SATO — product brief

**Senior Agentic Trading Orchestrator (SATO)** is a production-shaped multi-agent system that researches markets, applies deterministic risk rules, and executes equities through Robinhood’s Trading MCP (or a first-class paper adapter).

It is fully automatic once started. Safety comes from **code**, not from asking the LLM to “be careful.”

## Architecture

```
Supervisor (LangGraph)
├── Research Agent     — read-only tools → structured MarketSignal
├── Risk / sizing gate — pure Python (no LLM) → RiskDecision + quantity
└── Execution Agent    — only node with order write tools + idempotency keys
```

### Design principles

- Only execution can place orders.
- Sizing, exposure, and circuit breakers are deterministic and unit-tested.
- Paper trading is a swappable `BrokerAdapter`, not a fake mode bolted on.
- Live requires two independent flags and micro notional caps.
- CI never calls the live broker.

## Stack

| Component | Choice |
|-----------|--------|
| Orchestration | LangGraph + checkpointers |
| MCP | `langchain-mcp-adapters` + Robinhood Trading MCP |
| Broker boundary | `BrokerAdapter` (paper / Robinhood) |
| Schemas | Pydantic v2 |
| Tracing | Optional LangSmith |
| Dashboard | Streamlit |
| Tests | pytest + mocked MCP / paper graph |

## What “done” means for v1

- Paper end-to-end path with no API keys
- Live read + optional micro order behind double flags
- Feature-based research + offline `sato backtest` hygiene metrics
- Vol-aware risk gate with name/corr caps and persistent halt
- Decision JSONL + dashboard
- Unit + integration tests and paper-only GitHub Actions CI

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for tradeoffs and [`README.md`](README.md) for how to run it.
