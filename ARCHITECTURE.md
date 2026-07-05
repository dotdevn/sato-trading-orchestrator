# SATO Architecture

This document explains **why** the system is shaped the way it is — the design decisions behind the control plane — not a file-by-file tour.

## Goal

A production-shaped agentic trading control plane: controllable multi-agent orchestration, deterministic financial safety outside the LLM, vendor abstraction, observability, and tests that never require a live broker.

## Control plane

```text
load_account → research → risk_gate → (execute | finalize) → finalize
```

| Node | LLM? | Writes orders? | Responsibility |
|------|------|----------------|----------------|
| `load_account` | No | No | Snapshot via `BrokerAdapter` |
| `research` | Optional | No | Structured `MarketSignal`s (LLM or rule fallback) |
| `risk_gate` | **No** | No | Approve/reject + size (pure Python) |
| `execute` | No | **Yes** | `review_order` → `place_order` with UUID idempotency |
| `finalize` | No | No | Append decision JSONL for dashboard / audit |

Routing after risk: if any decision is approved → execute; else → finalize.

## Design decisions

### 1. Risk gate is not an LLM

**Decision:** All position sizing, exposure limits, buying-power checks, and circuit breakers live in deterministic code (`src/sato/risk/`).

**Why:** Financial safety must be auditable and unit-testable. LLM judgment is acceptable for *whether a symbol looks interesting*; it is not acceptable as the sole authority on *how many shares*.

**Tradeoff:** Less “autonomous creativity” on sizing. That is intentional.

### 2. Least-privilege tool access

**Decision:** Research never receives `place_*` / `cancel_*` MCP tools. Execution places orders only through `BrokerAdapter.place_order` after risk approval, and always reviews first on the live path.

**Why:** Even if research is jailbroken or hallucinates an order, it cannot call write tools. Quantity still comes from the risk gate.

### 3. BrokerAdapter abstraction (paper is first-class)

**Decision:** Graph nodes depend on `BrokerAdapter`, not Robinhood. `PaperBrokerAdapter` and `RobinhoodMCPAdapter` are swappable.

**Why:** Robinhood’s Trading MCP has no paper sandbox. Without a first-class simulator, every iteration would risk capital or be untestable.

**Tradeoff:** Paper fills are simplified vs venue microstructure. Good enough for demos and CI; not a market-simulator research product.

### 4. Double flag for live trading

**Decision:** Live requires both `EXECUTION_MODE=live` and `ALLOW_LIVE_TRADING=true`. Effective notional is `min(MAX_NOTIONAL_PER_TRADE_USD, MAX_LIVE_POSITION_SIZE)`.

**Why:** A single flipped env var is too easy. CI and local defaults stay paper.

### 5. Self-contained MCP OAuth

**Decision:** Live auth resolves `ROBINHOOD_MCP_ACCESS_TOKEN` → cached token file → browser OAuth with **dynamic client registration** + PKCE. Account scoping uses MCP’s `account_number` field from `ROBINHOOD_AGENTIC_ACCOUNT_ID`.

**Why:** Host IDE OAuth (Cursor/Codex) does not automatically feed `MultiServerMCPClient`. The adapter owns auth so CLI demos work unattended after the first login.

**Tradeoff:** Token refresh on expiry is still manual / re-login (acceptable for v1).

### 6. Idempotency on place

**Decision:** Every order carries a client-generated UUID. Adapters short-circuit duplicate `client_order_id`s.

**Why:** Retries and graph re-entrancy must not double-submit.

### 7. Sqlite checkpointer by default

**Decision:** Durable graph state via Sqlite; Postgres available as an optional dependency.

**Why:** Zero-infra demos. Postgres is a documented production step, not a day-one requirement.

### 8. Observability without ceremony

**Decision:** JSONL decision log + Streamlit dashboard + optional LangSmith.

**Why:** Enough to explain a run (“here’s the signal, reject reason, fill”) without operating a full observability stack.

### 9. Research is measurable, not marketed alpha

**Decision:** Feature matrix (Wilder RSI, SMA, multi-horizon returns, ATR, vol) + cross-sectional ranking; optional LLM over the same matrix; `sato backtest` for offline hygiene metrics.

**Why:** Candidates should be inspectable and replayable. Claiming edge from a one-shot LLM call is dishonest.

### 10. Risk budgets over flat micro caps alone

**Decision:** Vol-targeted sizing (ATR) under a hard notional ceiling; per-name and pairwise-corr caps; budgeted picks by confidence×score; circuit halt persisted across runs.

**Why:** Flat `$50` caps are necessary blast-radius controls but are not portfolio construction.

## Threat model (condensed)

| Threat | Mitigation |
|--------|------------|
| LLM invents size | Risk gate owns quantity |
| LLM calls place tools | Research never gets write tools |
| Accidental live in CI | Double flag + `assert_safe_for_ci` + GHA paper env |
| Wrong Robinhood account | Explicit `account_number` on scoped tools; Agentic account only |
| Duplicate submits | Client idempotency keys |
| Unbounded loss | Daily loss / exposure / open-position / notional / name / corr caps |
| Halt forgotten next run | Persisted circuit state + `sato risk-reset` |

## What we deliberately do not do (v1)

- Human-in-the-loop approval UI per trade  
- Options / crypto / multi-leg  
- Multi-broker beyond the adapter interface  
- LLM-generated sizing  
- Claiming alpha  
- Full FINRA PDT engine / mean-variance optimization  
