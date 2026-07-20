"""
learning_velocity.py
====================
How fast does a bitemporal series converge to its final value?

Uses **Polars** (not pandas).
"""

from __future__ import annotations

from typing import Optional

import polars as pl

from bitemporal.series import BitemporalSeries


def convergence_curve(series: BitemporalSeries, period: str) -> pl.DataFrame:
    """Fraction of total revision accumulated at each vintage lag.

    Returns a DataFrame with columns ``lag_months``, ``frac`` (empty if no
    revision path exists).
    """
    hist = series.revision_history(period)
    if hist.height < 2:
        return pl.DataFrame(schema={"lag_months": pl.Int64, "frac": pl.Float64})
    first_val = float(hist["value"][0])
    final_val = float(hist["value"][-1])
    total = final_val - first_val
    if total == 0:
        return pl.DataFrame(schema={"lag_months": pl.Int64, "frac": pl.Float64})
    first_date = hist["vintage_date"][0]
    lags, fracs = [], []
    for vd, val in zip(hist["vintage_date"].to_list(), hist["value"].to_list()):
        lag = (vd.year - first_date.year) * 12 + (vd.month - first_date.month)
        frac = (val - first_val) / total
        lags.append(lag)
        fracs.append(round(float(frac), 6))
    return pl.DataFrame({"lag_months": lags, "frac": fracs})


def half_life(series: BitemporalSeries, period: str) -> Optional[float]:
    """Months from first release until 50% of the total revision has arrived."""
    tr = series.total_revision(period)
    if tr is None or abs(tr) == 0:
        return None
    curve = convergence_curve(series, period)
    if curve.height < 2:
        return None
    crossed = curve.filter(pl.col("frac").abs() >= 0.5)
    if crossed.height == 0:
        return None
    return float(crossed["lag_months"][0])


def estate_velocity(series: BitemporalSeries) -> pl.DataFrame:
    """Half-life computed for every revised period across the estate."""
    rev = series.revised_periods()
    if rev.height == 0:
        return pl.DataFrame(
            schema={
                "period": pl.Date,
                "total_revision": pl.Float64,
                "n_revisions": pl.Int64,
                "half_life_months": pl.Float64,
            }
        )
    rows = []
    for row in rev.iter_rows(named=True):
        period = row["period"]
        hl = half_life(series, period.isoformat() if hasattr(period, "isoformat") else str(period))
        rows.append(
            {
                "period": period,
                "total_revision": row["total_revision"],
                "n_revisions": row["n_revisions"],
                "half_life_months": hl,
            }
        )
    return pl.DataFrame(rows)


def compare_domains(*series_list: BitemporalSeries, labels: list[str]) -> pl.DataFrame:
    """Side-by-side half-life summary across domains."""
    if len(series_list) != len(labels):
        raise ValueError("labels must match series_list length")
    rows = []
    for s, label in zip(series_list, labels):
        vel = estate_velocity(s)
        if vel.height == 0:
            rows.append(
                {
                    "domain": label,
                    "n_revised": 0,
                    "median_half_life": None,
                    "mean_abs_revision": None,
                }
            )
            continue
        hl = vel["half_life_months"].drop_nulls()
        rows.append(
            {
                "domain": label,
                "n_revised": vel.height,
                "median_half_life": float(hl.median()) if hl.len() else None,
                "mean_abs_revision": float(vel["total_revision"].abs().mean()),
            }
        )
    return pl.DataFrame(rows)
