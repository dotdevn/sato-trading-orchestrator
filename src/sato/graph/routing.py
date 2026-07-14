"""Graph routing helpers."""

from __future__ import annotations

from typing import Any


def should_execute(state: dict[str, Any]) -> str:
    """Route to execute if any risk decision is approved; else finalize."""
    decisions = state.get("risk_decisions") or []
    if any(d.get("approved") for d in decisions):
        return "execute"
    return "finalize"
