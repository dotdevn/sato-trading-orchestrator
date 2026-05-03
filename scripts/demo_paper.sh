#!/usr/bin/env bash
# Paper demo path — no live broker, no API keys required.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Never inherit a developer shell that exported live flags.
export EXECUTION_MODE=paper
export ALLOW_LIVE_TRADING=false

echo "==> uv sync"
uv sync --all-extras

echo "==> paper-demo (Research → Risk → Execute on PaperBrokerAdapter)"
uv run sato paper-demo

echo "==> unit + integration tests"
uv run pytest tests/unit tests/integration -q

echo "==> status"
uv run sato status

echo ""
echo "OK: paper demo path complete."
echo "Optional: uv run sato dashboard"
echo "Optional live read (real account): EXECUTION_MODE=live ALLOW_LIVE_TRADING=true uv run python scripts/smoke_live_read.py"
