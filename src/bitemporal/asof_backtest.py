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

The Sahm Rule (Claudia Sahm, 2019): a recession signal fires when the 3-month
moving average of the unemployment rate rises at least 0.50 percentage points
above its low over the prior 12 months. It is a clean test case because it is
defined on the very series that gets revised, so the trigger month can move
when the underlying numbers are revised after the fact.
"""

from __future__ import annotations

import pandas as pd

from bitemporal.series import BitemporalSeries


# --------------------------------------------------------------------- #
# 1. The as-of join: attach each decision the value it could have seen
# --------------------------------------------------------------------- #
def asof_join(decisions: pd.DataFrame, series: BitemporalSeries) -> pd.DataFrame:
    """Point-in-time join.

    `decisions` has columns [decision_date, period]. For each row we attach:
        known_value  -- series.as_of(period, decision_date)  (no look-ahead)
        latest_value -- the value we would read today        (look-ahead)
        leak         -- latest_value - known_value           (the bias)
    """
    out = decisions.copy()
    known, latest = [], []
    for _, row in out.iterrows():
        known.append(series.as_of(row["period"], row["decision_date"]))
        latest.append(series.latest(row["period"]))
    out["known_value"] = known
    out["latest_value"] = latest
    out["leak"] = [
        None if k is None or l is None else round(l - k, 4)
        for k, l in zip(known, latest)
    ]
    return out


# --------------------------------------------------------------------- #
# 2. The signal under test
# --------------------------------------------------------------------- #
def sahm_trigger(level: pd.Series) -> pd.DataFrame:
    """Compute the Sahm recession indicator from a monthly UNRATE series.

    Returns a frame indexed by period with the 3-month average, the trailing
    12-month low of that average, the gap, and a boolean `triggered`.
    """
    level = level.sort_index()
    ma3 = level.rolling(3).mean()
    low12 = ma3.rolling(12).min()
    gap = (ma3 - low12).round(2)
    return pd.DataFrame(
        {"ma3": ma3.round(3), "low12": low12.round(3), "gap": gap,
         "triggered": gap >= 0.50}
    )


# --------------------------------------------------------------------- #
# 3. Revised-vs-as-known comparison
# --------------------------------------------------------------------- #
def compare_vintages(
    series: BitemporalSeries,
    early_vintage: str,
    late_vintage: str,
) -> pd.DataFrame:
    """Run the Sahm trigger on two snapshots and surface the months that flip."""
    early = series.snapshot(early_vintage)
    late = series.snapshot(late_vintage)

    se = sahm_trigger(early)["triggered"]
    sl = sahm_trigger(late)["triggered"]

    joined = pd.DataFrame({"as_known": se, "revised": sl}).dropna()
    flips = joined[joined["as_known"] != joined["revised"]]
    return flips


def leak_score(
    series: BitemporalSeries,
    early_vintage: str | None = None,
    late_vintage: str | None = None,
) -> dict:
    """Single-number look-ahead bias between two knowledge dates.

    Compares the series as known on ``early_vintage`` to the series as known
    on ``late_vintage`` (default: first substantial vintage vs latest).

    The headline ``leak_score_pp`` is the mean absolute revision in percentage
    points over overlapping periods — what a naive backtest quietly absorbs.
    """
    vintages = series.vintages()
    if len(vintages) < 2:
        raise ValueError("leak_score needs at least two vintages")

    late = pd.Timestamp(late_vintage) if late_vintage else vintages[-1]
    if early_vintage:
        early = pd.Timestamp(early_vintage)
    else:
        # Prefer the earliest vintage whose snapshot is "full enough" to compare
        # against the latest (skips sparse ALFRED anchors like 1990-02-02).
        latest_n = len(series.snapshot(str(late.date())))
        threshold = max(24, int(0.5 * latest_n))
        early = vintages[0]
        for v in vintages[:-1]:
            if len(series.snapshot(str(v.date()))) >= threshold:
                early = v
                break

    if early >= late:
        raise ValueError("early_vintage must be strictly before late_vintage")

    early_s = str(early.date())
    late_s = str(late.date())
    known = series.snapshot(early_s)
    latest = series.snapshot(late_s)
    joined = pd.DataFrame({"known": known, "latest": latest}).dropna()
    joined["leak"] = joined["latest"] - joined["known"]

    flips = compare_vintages(series, early_s, late_s)
    abs_leak = joined["leak"].abs()
    n_revised = int((joined["leak"] != 0).sum())

    return {
        "early_vintage": early_s,
        "late_vintage": late_s,
        "n_periods": int(len(joined)),
        "n_revised": n_revised,
        "mean_abs_leak_pp": float(abs_leak.mean()) if len(joined) else float("nan"),
        "max_abs_leak_pp": float(abs_leak.max()) if len(joined) else float("nan"),
        "leak_score_pp": float(abs_leak.mean()) if len(joined) else float("nan"),
        "sahm_flips": int(len(flips)),
        "sahm_flip_months": [str(pd.Timestamp(i).date()) for i in flips.index],
    }


def _demo() -> None:
    from bitemporal._paths import DATA_DIR

    csv_path = DATA_DIR / "unrate_vintages.csv"
    s = BitemporalSeries.from_csv(csv_path)

    print("=" * 64)
    print("1. AS-OF JOIN: the same questions, asked at different times")
    print("=" * 64)
    decisions = pd.DataFrame(
        {
            # An analyst standing on each date, asking about a recent month.
            "decision_date": ["2018-03-01", "2020-06-01", "2025-12-01"],
            "period": ["2017-09-01", "2020-04-01", "2017-09-01"],
        }
    )
    joined = asof_join(decisions, s)
    print(joined.to_string(index=False))
    print(
        "\nThe 2017-09 rate was 4.2 to anyone asking in 2018, but 4.3 to anyone\n"
        "asking today. A backtest that uses 4.3 for a 2018 decision is cheating."
    )

    print("\n" + "=" * 64)
    print("2. REVISED vs AS-KNOWN: does the Sahm signal move under revision?")
    print("=" * 64)
    flips = compare_vintages(s, "2020-05-08", "2025-07-03")
    if flips.empty:
        print("No Sahm-trigger month flips between these two vintages on the")
        print("overlapping window -- the revisions are real but sub-threshold here.")
        print("(With the full monthly FRED vintage panel, borderline triggers do")
        print(" flip; see bitemporal.fetch_vintages to reproduce at full resolution.)")
    else:
        print(flips.to_string())

    print("\n" + "=" * 64)
    print("3. The signal itself, on the latest real series")
    print("=" * 64)
    latest = s.snapshot("2025-07-03")
    sahm = sahm_trigger(latest)
    fired = sahm[sahm["triggered"]]
    print(f"Months the Sahm rule fired (latest vintage): {len(fired)}")
    print("Most recent firing window:")
    print(fired.tail(3).to_string())


if __name__ == "__main__":
    _demo()
