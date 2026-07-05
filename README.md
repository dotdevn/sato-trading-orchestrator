# SATO — Senior Agentic Trading Orchestrator

LangGraph trading control plane: **Research → Deterministic Risk Gate → Execution**, with Robinhood Trading MCP behind a swappable `BrokerAdapter`.

Paper is the default. Live trading requires two explicit flags, micro notional caps, and never runs in CI.

> Not a hedge fund and not investment advice. Architectural safety ≠ guaranteed returns.

## Why it is shaped this way

| Concern | Approach |
|---------|----------|
| Least privilege | Research never receives write/order tools |
| Deterministic safety | Risk and sizing are pure Python — unit-tested, no LLM |
| Vendor lock-in | `BrokerAdapter` swaps paper ↔ Robinhood MCP |
| Live blast radius | Paper default + double live flags + micro notional caps |
| Research hygiene | Feature matrix + cross-sectional rank + offline `sato backtest` |
| Portfolio construction | Vol-targeted sizing, name/corr caps, budgeted picks, persistent halt |
| Observability | Decision JSONL + optional LangSmith + Streamlit dashboard |
| Testability | Full graph tests with paper broker; CI never touches live |

Tradeoffs: [`ARCHITECTURE.md`](ARCHITECTURE.md). Product brief: [`context.md`](context.md).

Research emits **signal candidates** and offline eval metrics. It is not a marketed alpha product.

## Architecture

```
Supervisor (LangGraph)
├── load_account   (adapter, no LLM)
├── research       (LLM or rule-based fallback; read-only)
├── risk_gate      (pure Python — sizing, exposure, circuit breakers)
├── execute        (review_order → place_order + UUID idempotency)
└── finalize       (decision JSONL log)
```

```mermaid
flowchart TD
  CLI["sato run"] --> Graph["LangGraph"]
  Graph --> Load["load_account"]
  Load --> Research["research"]
  Research --> Risk["risk_gate"]
  Risk -->|approved| Exec["execute"]
  Risk -->|all rejected| Final["finalize"]
  Exec --> Final
  Load --> Adapter["BrokerAdapter"]
  Exec --> Adapter
  Adapter --> Paper["PaperBrokerAdapter"]
  Adapter --> RH["RobinhoodMCPAdapter"]
```

## Quick start (5 minutes)

Requires [uv](https://docs.astral.sh/uv/) and Python 3.11+.

```bash
git clone https://github.com/dotdevn/sato-trading-orchestrator.git
cd sato-trading-orchestrator
uv sync --all-extras
cp .env.example .env

uv run sato paper-demo          # Research → Risk → Execute (paper)
uv run sato status              # secrets redacted
uv run pytest tests/unit tests/integration -q
# optional: uv run sato dashboard
```

One-shot demo:

```bash
bash scripts/demo_paper.sh
```

No API keys are required for paper mode. Set `XAI_API_KEY` only if you want Grok research instead of the rule-based fallback.

## CLI

```bash
uv run sato status
uv run sato run --mode paper
uv run sato run --mode paper --force-rules
uv run sato paper-demo
uv run sato backtest --days 252   # offline hygiene metrics (fixture walks)
uv run sato risk-reset            # clear persisted circuit halt
uv run sato dashboard
uv run sato run --mode live   # requires double flags + OAuth + account id
```

## Safety

1. Default execution = **paper**.
2. Live requires `EXECUTION_MODE=live` **and** `ALLOW_LIVE_TRADING=true`.
3. Risk gate is pure Python and unit-tested; the LLM never chooses quantity. Sizing is volatility-aware with hard notional ceilings.
4. Live path always `review_order` then `place_order` with client idempotency keys.
5. Account-scoped MCP calls pass `account_number` from `ROBINHOOD_AGENTIC_ACCOUNT_ID`.
6. CI forces paper + mocks; live Robinhood is never called from tests.
7. Circuit halts persist across runs (`sato risk-reset` to clear; auto-clears next session by default).

| Parameter | Default |
|-----------|---------|
| `MAX_NOTIONAL_PER_TRADE_USD` | `50` |
| `MAX_LIVE_POSITION_SIZE` | `50` |
| `MAX_OPEN_POSITIONS` | `3` |
| `MAX_DAILY_LOSS_USD` | `25` |
| `RISK_PER_TRADE_PCT` | `0.005` |
| `MAX_NAME_PCT` | `0.10` |
| `MAX_PAIRWISE_CORR` | `0.75` |
| `MIN_CONFIDENCE` | `0.55` |
| `EXECUTION_MODE` | `paper` |
| `ALLOW_LIVE_TRADING` | `false` |

## Live path (optional)

```bash
# In .env — keep false until you intend live
# EXECUTION_MODE=live
# ALLOW_LIVE_TRADING=true
# ROBINHOOD_AGENTIC_ACCOUNT_ID=<your Agentic account_number>

export EXECUTION_MODE=live ALLOW_LIVE_TRADING=true
uv run python get_robinhood_token.py          # browser OAuth if needed
uv run python scripts/smoke_live_read.py      # portfolio + quotes only
# uv run python scripts/smoke_live_micro_order.py  # real order ≤ max notional
```

First connect opens a browser for Robinhood MCP OAuth (dynamic client registration + PKCE). Token cache: `~/.sato/robinhood_token.json`.

**Do not enable live in CI.**

## Layout

```
src/sato/
  agents/     research + execution
  research/   features, ranking, offline backtest + metrics
  brokers/    paper + Robinhood MCP adapters
  graph/      LangGraph nodes + builder
  risk/       deterministic gate, vol sizing, circuit state
  models/     pydantic state / signals / orders
  observability/
  dashboard/  Streamlit
  cli.py
scripts/      paper + live smokes, demo_paper.sh
tests/        unit + integration (mocked / paper only)
```

## Non-goals (v1)

Options / crypto / multi-leg · human approval UI per trade · multi-broker beyond the adapter · LLM-generated sizing · Kubernetes · claiming alpha / marketed strategy returns

## License

[MIT](LICENSE). Not investment advice — live trading can lose real money; you are solely responsible for any orders this software places.
