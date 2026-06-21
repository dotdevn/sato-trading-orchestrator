"""Persistent circuit-breaker / risk halt state across runs."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path


@dataclass
class RiskHaltState:
    circuit_open: bool = False
    reason: str = ""
    opened_at: str = ""
    trading_day: str = ""

    def as_dict(self) -> dict:
        return {
            "circuit_open": self.circuit_open,
            "reason": self.reason,
            "opened_at": self.opened_at,
            "trading_day": self.trading_day,
        }


def load_risk_state(path: str | Path) -> RiskHaltState:
    p = Path(path).expanduser()
    if not p.exists():
        return RiskHaltState()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return RiskHaltState()
    return RiskHaltState(
        circuit_open=bool(data.get("circuit_open")),
        reason=str(data.get("reason") or ""),
        opened_at=str(data.get("opened_at") or ""),
        trading_day=str(data.get("trading_day") or ""),
    )


def save_risk_state(path: str | Path, state: RiskHaltState) -> None:
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state.as_dict(), indent=2), encoding="utf-8")


def clear_risk_state(path: str | Path) -> None:
    save_risk_state(path, RiskHaltState())


def resolve_circuit_open(
    path: str | Path,
    *,
    trading_day: str | None = None,
    reset_each_session: bool = True,
) -> RiskHaltState:
    """
    Load persisted halt. If `reset_each_session`, clear when calendar day changes.
    """
    state = load_risk_state(path)
    today = trading_day or date.today().isoformat()
    if reset_each_session and state.circuit_open and state.trading_day and state.trading_day != today:
        clear_risk_state(path)
        return RiskHaltState()
    return state


def trip_circuit(
    path: str | Path,
    reason: str,
    *,
    trading_day: str | None = None,
) -> RiskHaltState:
    state = RiskHaltState(
        circuit_open=True,
        reason=reason,
        opened_at=datetime.now(timezone.utc).isoformat(),
        trading_day=trading_day or date.today().isoformat(),
    )
    save_risk_state(path, state)
    return state
