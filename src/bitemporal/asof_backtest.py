"""
asof_backtest.py
================
Why bitemporal correctness is not academic: the same rule, evaluated against
"the data as it exists today" versus "the data as it existed at decision time,"
can give different answers. The first number is a backtest. The second is what
would actually have happened. Only the second one is allowed to be optimistic.

This module provides:

    asof_join(decisions, series)   -- a point-in-time-correct as-of join
    sahm_trigger(level_series)     -- the Sahm recession indicator
    compare_vintages(series, ...)  -- run a signal on revised vs as-known data

Uses **Polars** (not pandas).
"""

from __future__ import annotations

from datetime import date

import polars as pl

from bitemporal.series import BitemporalSeries


def asof_join(decisions: pl.DataFrame, series: BitemporalSeries) -> pl.DataFrame:
    """Point-in-time join.

    `decisions` has columns [decision_date, period]. For each row we attach:
        known_value  -- series.as_of(period, decision_date)  (no look-ahead)
        latest_value -- the value we would read today        (look-ahead)
        leak         -- latest_value - known_value           (the bias)
    """
    known, latest, leaks = [], [], []
    for row in decisions.iter_rows(named=True):
        k = series.as_of(row["period"], row["decision_date"])
        l = series.latest(row["period"])
        known.append(k)
        latest.append(l)
        leaks.append(None if k is None or l is None else round(l - k, 4))
    return decisions.with_columns(
        pl.Series("known_value", known, dtype=pl.Float64),
        pl.Series("latest_value", latest, dtype=pl.Float64),
        pl.Series("leak", leaks, dtype=pl.Float64),
    )


def sahm_trigger(level: pl.DataFrame) -> pl.DataFrame:
    """Compute the Sahm recession indicator from a monthly UNRATE snapshot.

    `level` is a snapshot DataFrame with columns ``period``, ``value``.
    Returns a frame with ma3, low12, gap, and boolean `triggered`.
    """
    level = level.sort("period")
    return (
        level.with_columns(
            pl.col("value").rolling_mean(window_size=3).alias("ma3"),
        )
        .with_columns(
            pl.col("ma3").rolling_min(window_size=12).alias("low12"),
        )
        .with_columns(
            (pl.col("ma3") - pl.col("low12")).round(2).alias("gap"),
        )
        .with_columns(
            (pl.col("gap") >= 0.50).alias("triggered"),
            pl.col("ma3").round(3),
            pl.col("low12").round(3),
        )
    )


def compare_vintages(
    series: BitemporalSeries,
    early_vintage: str,
    late_vintage: str,
) -> pl.DataFrame:
    """Run the Sahm trigger on two snapshots and surface the months that flip."""
    early = series.snapshot(early_vintage)
    late = series.snapshot(late_vintage)

    se = sahm_trigger(early).select(["period", pl.col("triggered").alias("as_known")])
    sl = sahm_trigger(late).select(["period", pl.col("triggered").alias("revised")])
    joined = se.join(sl, on="period", how="inner").drop_nulls()
    return joined.filter(pl.col("as_known") != pl.col("revised"))


def leak_score(
    series: BitemporalSeries,
    early_vintage: str | None = None,
    late_vintage: str | None = None,
) -> dict:
    """Single-number look-ahead bias between two knowledge dates."""
    vintages = series.vintages()
    if len(vintages) < 2:
        raise ValueError("leak_score needs at least two vintages")

    late: date = date.fromisoformat(late_vintage) if late_vintage else vintages[-1]
    if early_vintage:
        early = date.fromisoformat(early_vintage)
    else:
        latest_n = series.snapshot(late).height
        threshold = max(24, int(0.5 * latest_n))
        early = vintages[0]
        for v in vintages[:-1]:
            if series.snapshot(v).height >= threshold:
                early = v
                break

    if early >= late:
        raise ValueError("early_vintage must be strictly before late_vintage")

    early_s = early.isoformat()
    late_s = late.isoformat()
    known = series.snapshot(early_s).rename({"value": "known"})
    latest = series.snapshot(late_s).rename({"value": "latest"})
    joined = known.join(latest, on="period", how="inner").drop_nulls()
    joined = joined.with_columns((pl.col("latest") - pl.col("known")).alias("leak"))

    flips = compare_vintages(series, early_s, late_s)
    abs_leak = joined["leak"].abs()
    n_revised = int((joined["leak"] != 0).sum())

    return {
        "early_vintage": early_s,
        "late_vintage": late_s,
        "n_periods": int(joined.height),
        "n_revised": n_revised,
        "mean_abs_leak_pp": float(abs_leak.mean()) if joined.height else float("nan"),
        "max_abs_leak_pp": float(abs_leak.max()) if joined.height else float("nan"),
        "leak_score_pp": float(abs_leak.mean()) if joined.height else float("nan"),
        "sahm_flips": int(flips.height),
        "sahm_flip_months": [str(p) for p in flips["period"].to_list()],
    }
