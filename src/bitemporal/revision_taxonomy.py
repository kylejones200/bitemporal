"""
revision_taxonomy.py
====================
Not every revision is the same kind of news.

Lag is evidence, not proof of cause. Uses **Polars** (not pandas).
"""

from __future__ import annotations

from datetime import date

import polars as pl

from bitemporal.series import BitemporalSeries, DateLike, _to_date


def _lag_months(period: date, knowledge_date: date) -> int:
    return (
        (knowledge_date.year - period.year) * 12
        + (knowledge_date.month - period.month)
    )


def _classify(lag: int) -> str:
    if lag <= 3:
        return "short_lag"
    if lag <= 60:
        return "medium_lag"
    return "long_lag"


def classify_revision(
    series: BitemporalSeries,
    vintage_a: DateLike,
    vintage_b: DateLike,
) -> pl.DataFrame:
    """Periods that revised between vintage_a and vintage_b, with lag classes."""
    vintage_b_d = _to_date(vintage_b)
    snap_a = series.snapshot(vintage_a).rename({"value": "a"})
    snap_b = series.snapshot(vintage_b).rename({"value": "b"})
    joined = snap_a.join(snap_b, on="period", how="inner")
    revised = (
        joined.with_columns((pl.col("b") - pl.col("a")).round(4).alias("delta"))
        .filter(pl.col("delta") != 0)
        .select(["period", "delta"])
    )
    if revised.height == 0:
        return pl.DataFrame(
            schema={
                "period": pl.Date,
                "delta": pl.Float64,
                "lag_months": pl.Int64,
                "revision_lag_class": pl.Utf8,
            }
        )
    lags = [_lag_months(p, vintage_b_d) for p in revised["period"].to_list()]
    return (
        revised.with_columns(
            pl.Series("lag_months", lags),
        )
        .with_columns(
            pl.col("lag_months").map_elements(_classify, return_dtype=pl.Utf8).alias(
                "revision_lag_class"
            )
        )
        .sort("period")
    )


def revision_signature(series: BitemporalSeries) -> pl.DataFrame:
    """All revision events across the full vintage panel, with lag classes."""
    vintages = series.vintages()
    empty = pl.DataFrame(
        schema={
            "period": pl.Date,
            "delta": pl.Float64,
            "lag_months": pl.Int64,
            "revision_lag_class": pl.Utf8,
            "vintage_pair": pl.Utf8,
        }
    )
    if len(vintages) < 2:
        return empty
    chunks = []
    for va, vb in zip(vintages[:-1], vintages[1:]):
        chunk = classify_revision(series, va, vb)
        if chunk.height == 0:
            continue
        chunk = chunk.with_columns(
            pl.lit(f"{va.isoformat()} → {vb.isoformat()}").alias("vintage_pair")
        )
        chunks.append(chunk)
    return pl.concat(chunks) if chunks else empty


def revision_events(series: BitemporalSeries) -> pl.DataFrame:
    """Every value change in knowledge order — efficient for dense vintage panels."""
    df = series.frame.sort(["period", "vintage_date"])
    changed = (
        df.with_columns(pl.col("value").shift(1).over("period").alias("_prev"))
        .filter(
            pl.col("_prev").is_not_null()
            & (pl.col("value").round(10) != pl.col("_prev").round(10))
        )
    )
    empty = pl.DataFrame(
        schema={
            "period": pl.Date,
            "delta": pl.Float64,
            "lag_months": pl.Int64,
            "revision_lag_class": pl.Utf8,
            "vintage_date": pl.Date,
        }
    )
    if changed.height == 0:
        return empty
    deltas = (changed["value"] - changed["_prev"]).round(4).to_list()
    lags = [
        _lag_months(p, vd)
        for p, vd in zip(changed["period"].to_list(), changed["vintage_date"].to_list())
    ]
    return pl.DataFrame(
        {
            "period": changed["period"],
            "delta": deltas,
            "lag_months": lags,
            "revision_lag_class": [_classify(l) for l in lags],
            "vintage_date": changed["vintage_date"],
        }
    ).sort(["period", "vintage_date"])
