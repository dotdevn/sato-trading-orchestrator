"""Research features, signal ranking, and offline backtest eval."""

from sato.research.backtest import BacktestResult, run_backtest
from sato.research.features import FeatureSnapshot, bars_to_closes, compute_features
from sato.research.metrics import PerformanceMetrics, compute_metrics
from sato.research.signals import rank_cross_section, score_features

__all__ = [
    "BacktestResult",
    "FeatureSnapshot",
    "PerformanceMetrics",
    "bars_to_closes",
    "compute_features",
    "compute_metrics",
    "rank_cross_section",
    "run_backtest",
    "score_features",
]
