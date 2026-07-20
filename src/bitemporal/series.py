"""
series.py
=========
A small, dependency-light engine for bitemporal time series.

A bitemporal fact carries two independent clocks:

    period        VALID TIME        -- when the fact is true about the world
    vintage_date  TRANSACTION TIME  -- when the fact became knowable to us

Most "time series" code silently collapses these into one, which is why
backtests leak the future and dashboards quietly rewrite history. This module
keeps both clocks explicit and gives you point-in-time-correct reads:

    series.as_of(period, knowledge_date)   # one value, as known on a date
    series.snapshot(knowledge_date)        # the whole series, as known then
    series.revision_history(period)        # how one observation changed
    series.to_scd2()                       # compact validity-interval table

Storage and computation use **Polars** (not pandas). The production audit path
is the native Rust engine; this module remains the Python reference oracle.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Optional, Union

import polars as pl

DateLike = Union[str, date, datetime]


def _to_date(value: DateLike) -> date:
    """Parse a date-like value to ``datetime.date`` (Polars Date)."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    # Accept ISO date or datetime; truncate time.
    if "T" in s:
        s = s.split("T", 1)[0]
    if " " in s:
        s = s.split(" ", 1)[0]
    return date.fromisoformat(s)


@dataclass
class BitemporalSeries:
    """A tidy long table of (period, vintage_date, value) facts (Polars)."""

    frame: pl.DataFrame  # columns: period (Date), vintage_date (Date), value (Float64)

    # ------------------------------------------------------------------ #
    # construction
    # ------------------------------------------------------------------ #
    @classmethod
    def from_csv(
        cls,
        path: str | Path,
        period_col: str = "period",
        vintage_col: str = "vintage_date",
        value_col: str = "unrate",
    ) -> "BitemporalSeries":
        raw = pl.read_csv(path, try_parse_dates=False)
        return cls.from_frame(raw, period_col=period_col, vintage_col=vintage_col, value_col=value_col)

    @classmethod
    def from_frame(
        cls,
        df: pl.DataFrame,
        period_col: str = "period",
        vintage_col: str = "vintage_date",
        value_col: str = "unrate",
    ) -> "BitemporalSeries":
        out = df.select(
            pl.col(period_col).cast(pl.Utf8).str.to_date(strict=False).alias("period"),
            pl.col(vintage_col).cast(pl.Utf8).str.to_date(strict=False).alias("vintage_date"),
            pl.col(value_col).cast(pl.Float64, strict=False).alias("value"),
        ).drop_nulls(subset=["value", "period", "vintage_date"])
        # If a (period, vintage_date) pair repeats, keep the last one
        # (file/row order: reverse, unique keep first, reverse back).
        out = (
            out.with_row_index("_i")
            .sort(["period", "vintage_date", "_i"])
            .unique(subset=["period", "vintage_date"], keep="last")
            .drop("_i")
            .sort(["period", "vintage_date"])
        )
        return cls(out)

    # ------------------------------------------------------------------ #
    # transaction-time reads (the whole point)
    # ------------------------------------------------------------------ #
    def as_of(self, period: DateLike, knowledge_date: DateLike) -> Optional[float]:
        """Value for `period` as it was known on `knowledge_date`.

        Returns None if, on that date, the value had not been published yet --
        which is itself the correct, honest answer.
        """
        p = _to_date(period)
        kd = _to_date(knowledge_date)
        rows = self.frame.filter(
            (pl.col("period") == p) & (pl.col("vintage_date") <= kd)
        )
        if rows.height == 0:
            return None
        # Latest eligible vintage (max vintage_date).
        return float(rows.sort("vintage_date")["value"][-1])

    def snapshot(self, knowledge_date: DateLike) -> pl.DataFrame:
        """The entire series exactly as it stood on `knowledge_date`.

        Returns a DataFrame with columns ``period``, ``value``, sorted by
        period. Periods not yet observed on that date are absent.
        """
        kd = _to_date(knowledge_date)
        visible = self.frame.filter(pl.col("vintage_date") <= kd)
        if visible.height == 0:
            return pl.DataFrame(
                schema={"period": pl.Date, "value": pl.Float64}
            )
        return (
            visible.sort(["period", "vintage_date"])
            .group_by("period", maintain_order=True)
            .agg(pl.col("value").last())
            .sort("period")
        )

    def snapshot_series(self, knowledge_date: DateLike) -> dict[date, float]:
        """Snapshot as a period→value mapping (handy for overlap math)."""
        snap = self.snapshot(knowledge_date)
        return dict(zip(snap["period"].to_list(), snap["value"].to_list()))

    # ------------------------------------------------------------------ #
    # valid-time / revision analytics
    # ------------------------------------------------------------------ #
    def revision_history(self, period: DateLike) -> pl.DataFrame:
        """Every distinct value ever carried for `period`, in knowledge order.

        Consecutive vintages that report the same number are collapsed.
        """
        p = _to_date(period)
        rows = (
            self.frame.filter(pl.col("period") == p)
            .sort("vintage_date")
        )
        if rows.height == 0:
            return pl.DataFrame(schema={"vintage_date": pl.Date, "value": pl.Float64})
        return (
            rows.with_columns(pl.col("value").shift(1).alias("_prev"))
            .filter(pl.col("_prev").is_null() | (pl.col("value") != pl.col("_prev")))
            .select(["vintage_date", "value"])
        )

    def first_release(self, period: DateLike) -> Optional[float]:
        hist = self.revision_history(period)
        return None if hist.height == 0 else float(hist["value"][0])

    def latest(self, period: DateLike) -> Optional[float]:
        hist = self.revision_history(period)
        return None if hist.height == 0 else float(hist["value"][-1])

    def total_revision(self, period: DateLike) -> Optional[float]:
        """latest - first_release: how much the world's 'final' answer moved."""
        first, last = self.first_release(period), self.latest(period)
        if first is None or last is None:
            return None
        return round(last - first, 4)

    def revised_periods(self) -> pl.DataFrame:
        """All periods whose published value ever changed, with the delta."""
        recs = []
        for period in self.frame["period"].unique().sort().to_list():
            vals = (
                self.frame.filter(pl.col("period") == period)
                .sort("vintage_date")["value"]
            )
            uniq = vals.n_unique()
            if uniq > 1:
                first = float(vals[0])
                last = float(vals[-1])
                recs.append(
                    {
                        "period": period,
                        "first_release": first,
                        "latest": last,
                        "n_revisions": int(uniq - 1),
                        "total_revision": round(last - first, 4),
                    }
                )
        if not recs:
            return pl.DataFrame(
                schema={
                    "period": pl.Date,
                    "first_release": pl.Float64,
                    "latest": pl.Float64,
                    "n_revisions": pl.Int64,
                    "total_revision": pl.Float64,
                }
            )
        return pl.DataFrame(recs).sort("period")

    # ------------------------------------------------------------------ #
    # compact bitemporal representation (SCD Type 2 in transaction time)
    # ------------------------------------------------------------------ #
    def to_scd2(self) -> pl.DataFrame:
        """Collapse the panel into validity intervals in transaction time.

        For each period we emit one row per *stable value*, stamped with the
        knowledge window over which that value was the official answer:

            period, value, know_from, know_to, is_current

        `know_to` is null for the value that is still current.
        """
        out = []
        for period in self.frame["period"].unique().sort().to_list():
            grp = (
                self.frame.filter(pl.col("period") == period)
                .sort("vintage_date")
            )
            changed = (
                grp.with_columns(pl.col("value").shift(1).alias("_prev"))
                .filter(pl.col("_prev").is_null() | (pl.col("value") != pl.col("_prev")))
            )
            know_from = changed["vintage_date"].to_list()
            values = changed["value"].to_list()
            for i, (kf, val) in enumerate(zip(know_from, values)):
                know_to = know_from[i + 1] if i + 1 < len(know_from) else None
                out.append(
                    {
                        "period": period,
                        "value": val,
                        "know_from": kf,
                        "know_to": know_to,
                        "is_current": know_to is None,
                    }
                )
        if not out:
            return pl.DataFrame(
                schema={
                    "period": pl.Date,
                    "value": pl.Float64,
                    "know_from": pl.Date,
                    "know_to": pl.Date,
                    "is_current": pl.Boolean,
                }
            )
        return pl.DataFrame(out).sort(["period", "know_from"])

    # ------------------------------------------------------------------ #
    def vintages(self) -> list[date]:
        return sorted(self.frame["vintage_date"].unique().to_list())

    def n_facts(self) -> int:
        return self.frame.height

    def n_periods(self) -> int:
        return self.frame["period"].n_unique()

    def n_vintages(self) -> int:
        return self.frame["vintage_date"].n_unique()

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"BitemporalSeries(facts={self.n_facts():,}, "
            f"periods={self.n_periods():,}, "
            f"vintages={self.n_vintages()})"
        )


# ---------------------------------------------------------------------- #
# tiny CLI so the module is runnable on its own
# ---------------------------------------------------------------------- #
if __name__ == "__main__":
    from bitemporal._paths import DATA_DIR

    csv_path = DATA_DIR / "unrate_vintages.csv"
    s = BitemporalSeries.from_csv(csv_path)
    print(s, "\n")

    print("April 2020, as known on 2020-06-01 :", s.as_of("2020-04-01", "2020-06-01"))
    print("April 2020, as known on 2025-12-01 :", s.as_of("2020-04-01", "2025-12-01"))
    print("April 2020 total revision          :", s.total_revision("2020-04-01"))
    print()
    print("Revision history for 2017-09:")
    print(s.revision_history("2017-09-01"))
