"""Unit tests for offline backtest hygiene."""

from __future__ import annotations

from sato.research.backtest import run_backtest


def test_backtest_runs_deterministically() -> None:
    a = run_backtest(days=120, seed=42)
    b = run_backtest(days=120, seed=42)
    assert a.metrics.as_dict() == b.metrics.as_dict()
    assert len(a.equity_curve) == len(b.equity_curve)
    assert a.metrics.n_days > 50
    assert a.metrics.max_drawdown >= 0.0
    assert a.metrics.max_drawdown <= 1.0


def test_backtest_write_json(tmp_path) -> None:
    result = run_backtest(days=80, seed=1)
    path = tmp_path / "bt.json"
    result.write_json(path)
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert "equity_curve" in text
    assert "sharpe" in text
