"""In-process metrics counters."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Metrics:
    signals_generated: int = 0
    approvals: int = 0
    rejects: int = 0
    orders_placed: int = 0
    orders_filled: int = 0
    orders_rejected: int = 0
    circuit_trips: int = 0
    research_llm: int = 0
    research_fallback: int = 0
    extra: dict[str, int] = field(default_factory=dict)

    def record_decisions(self, approved: int, rejected: int) -> None:
        self.approvals += approved
        self.rejects += rejected

    def as_dict(self) -> dict[str, int]:
        base = {
            "signals_generated": self.signals_generated,
            "approvals": self.approvals,
            "rejects": self.rejects,
            "orders_placed": self.orders_placed,
            "orders_filled": self.orders_filled,
            "orders_rejected": self.orders_rejected,
            "circuit_trips": self.circuit_trips,
            "research_llm": self.research_llm,
            "research_fallback": self.research_fallback,
        }
        base.update(self.extra)
        return base


# Process-wide singleton for dashboard reads
METRICS = Metrics()
