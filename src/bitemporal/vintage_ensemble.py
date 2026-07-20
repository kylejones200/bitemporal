"""
vintage_ensemble.py
===================
Multiple vintages as an empirical forecast ensemble.

Uses **Polars** (not pandas).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np
import polars as pl

from bitemporal.revision_stats import revision_distribution
from bitemporal.series import BitemporalSeries


@dataclass
class VintageEnsemble:
    """Treat the panel's revision history as a calibration dataset."""

    series: BitemporalSeries

    def uncertainty_band(
        self, period: str, level: float = 0.95
    ) -> Optional[Tuple[float, float]]:
        dist = revision_distribution(self.series)
        if not dist or dist["n"] < 2:
            return None
        first = self.series.first_release(period)
        if first is None:
            return None
        deltas = dist["deltas"]
        alpha = 1 - level
        q_low = float(np.quantile(deltas, alpha / 2))
        q_high = float(np.quantile(deltas, 1 - alpha / 2))
        return (first + q_low, first + q_high)

    def coverage_rate(self, level: float = 0.95) -> dict:
        rev = self.series.revised_periods()
        if rev.height == 0:
            return {"coverage": float("nan"), "n_tested": 0}
        dist = revision_distribution(self.series)
        if not dist:
            return {"coverage": float("nan"), "n_tested": 0}
        deltas = dist["deltas"]
        alpha = 1 - level
        q_low = float(np.quantile(deltas, alpha / 2))
        q_high = float(np.quantile(deltas, 1 - alpha / 2))
        covered = 0
        eps = 1e-9
        for row in rev.iter_rows(named=True):
            first = row["first_release"]
            final = row["latest"]
            if (first + q_low - eps) <= final <= (first + q_high + eps):
                covered += 1
        n = rev.height
        return {
            "coverage": covered / n if n > 0 else float("nan"),
            "n_tested": n,
            "n_covered": covered,
            "level_requested": level,
            "q_low": q_low,
            "q_high": q_high,
        }

    def ensemble_snapshot(
        self, knowledge_date: str, level: float = 0.95
    ) -> pl.DataFrame:
        snap = self.series.snapshot(knowledge_date).rename({"value": "point_estimate"})
        dist = revision_distribution(self.series)
        if not dist:
            return snap
        deltas = dist["deltas"]
        alpha = 1 - level
        q_low = float(np.quantile(deltas, alpha / 2))
        q_high = float(np.quantile(deltas, 1 - alpha / 2))
        return snap.with_columns(
            (pl.col("point_estimate") + q_low).alias("lower"),
            (pl.col("point_estimate") + q_high).alias("upper"),
        ).sort("period")
