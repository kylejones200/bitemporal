# Reading the Receipts: Why Numbers Revise

*The unemployment rate revised again. But not all revisions are the same kind of news — and if your data pipeline treats them that way, you are throwing away the most diagnostic column in the dataset.*

---

If you have read the [first two articles](./the-two-clocks-bitemporal-time-series.md) in this series, you know that April 2020 unemployment reads 14.7% if you ask the 2020 vintage and 14.8% if you ask the 2025 vintage. You know that the 0.1-point difference is real, not noise, and that a backtest which reads the current number for a past decision is cheating. What neither article addressed is the question every analyst eventually asks: **what kind of revision was it?**

The answer matters more than it looks. A short-lag revision behaves differently from a medium-lag revision, which behaves differently from a long-lag revision that rewrites years of history. Those lag windows often correspond to different mechanisms: late-arriving respondent data, seasonal re-estimation, benchmark updates, methodology changes. But the lag itself is evidence, not proof. To prove cause for a particular changed cell, you need release notes or source documentation.

All the code is in the [repo](.). The small UNRATE demo keeps the mechanics readable; the Philadelphia Fed RTDSM corpus now gives the same taxonomy hundreds of vintages to work with.

---

## The three lag windows

The Bureau of Labor Statistics revises UNRATE through several channels, each operating on a different time horizon.

**Late-arriving respondent data** affects only the most recent one to three months. The monthly Current Population Survey closes before every response is in, and the following month's release quietly incorporates the stragglers. These revisions are small and short-lived — the number is still "fresh" and the correction is finishing the measurement, not changing the interpretation.

**Seasonal adjustment re-estimation** is the dominant mechanism for everything older than a few months. Every January, the BLS re-estimates the seasonal factors using an additional year of history, then revises roughly the previous sixty months of the adjusted series. This is the mechanism behind the 2014-04 revision from 6.3 to 6.2% that appears in our panel — a month that was three to six years old at the time it moved. The revision is equally small (±0.1pp, always) but the affected period is settled; the knowledge clock moved, not the world clock.

**Benchmark and population-control revisions** reach furthest back. They are less frequent but structurally larger: census-year updates, extraordinary demographic events (the COVID-era misclassification correction was one), methodology overhauls. These are the revisions that touch periods more than five years old and that can persist indefinitely because the underlying model of the world changed, not just the data.

The mechanisms share a diagnostic signature: **how old was the period when the revision arrived?** Late-arriving data usually has a lag of one to three months. Seasonal re-estimation usually lives in the four-to-sixty-month window. Benchmark and methodology changes often exceed sixty months. The lag is computable from the panel you already have. The cause is not always computable from lag alone.

---

## Classifying the lag

The `classify_revision` function compares two snapshots and tags each revision with its lag window:

```python
from bitemporal.revision_taxonomy import classify_revision, revision_signature
from bitemporal.panel import load_unrate_panel

s = load_unrate_panel(prefer_full=True).series

# What changed between the 2018 and 2025 vintages, and why?
result = classify_revision(s, "2018-02-02", "2025-07-03")
print(result)
```

```
        period  delta  lag_months revision_lag_class
2014-04-01  -0.1          134             long_lag
2015-03-01  -0.1          124             long_lag
2016-04-01  +0.1          111             long_lag
2017-09-01  +0.1           94             long_lag
2018-01-01  -0.1           89             long_lag
2019-12-01  +0.1           67             long_lag
2020-04-01  +0.1           63             long_lag
...
```

Every revision in the small UNRATE demo falls into the `long_lag` or `medium_lag` category. This is not surprising — the demonstration vintages are years apart, so any lag shorter than four months cannot appear.

The RTDSM benchmark changes that. Its monthly panels expose the short-lag corrections the demo cannot see:

```
series                 short_lag  medium_lag  long_lag
payrolls                   1453        3538      6267
industrial_production      1250        2777     14372
inflation                    51        1308       572
```

Those are not theoretical categories anymore. They are computable revision receipts. Payrolls has more than a thousand changes inside the short-lag window. Industrial production has thousands of medium- and long-lag changes. Inflation has a tighter revision process, but even there the lag distribution is visible.

`revision_signature` extends this across all vintage pairs in the panel:

```python
sig = revision_signature(s)
print(sig["revision_lag_class"].value_counts())
# long_lag      16
# medium_lag    10
```

Sixteen long-lag revisions and ten medium-lag revisions across the small unemployment panel, all ±0.1 percentage point. Across the RTDSM benchmark, the same classification produces **43,113** revision events: enough to analyze lag windows separately instead of using the taxonomy only as an explanatory device.

![Revision magnitude vs. lag: UNRATE demo and RTDSM payrolls](../figures/fig5_revision_signature.png)

The pattern in the figure is the article in one image. All UNRATE revisions are the same magnitude — because the BLS rounds UNRATE to one decimal place, ±0.1pp is the atomic unit of revision. But the lag dimension separates short-, medium-, and long-lag behavior. The 60-month boundary is not proof of mechanism, but it matches the documented seasonal re-estimation window and marks where longer-term structural revisions begin to dominate.

---

## Why the lag-class column belongs in your pipeline

Here is the implication that follows directly. Every as-of join already knows two things: the value before the revision and the value after it. The `revision_lag_class` is a third thing it can know for free, and it changes what a downstream model should inspect.

A `short_lag` revision to last month is consistent with the measurement finishing. It may be late respondent data, a correction, or a release-process artifact. A model that treats it as durable signal should prove that claim.

A `medium_lag` revision to a month two years ago is consistent with seasonal re-estimation. The revision is real and should propagate into any backtest that uses those months. Whether it changes a decision depends on whether the revision crosses a threshold — but now you know to check.

A `long_lag` revision to a month eight years ago is consistent with a benchmark, methodology, or base change. It changes the historical record long after the initial release. That makes it important, but it does not let the data file itself tell you why the cell moved.

The production pattern is one extra column: `revision_lag_class` alongside `value` and `vintage_date` in every row of your as-of join output. A consumer that does not care about the distinction can ignore it. A consumer that does — a risk model, a production alert, an anomaly detector — now has the information it needs to triage.

```python
# A revision-aware feature store row
{
    "period": "2014-04-01",
    "knowledge_date": "2025-07-03",
    "value": 6.2,
    "revision_lag_class": "long_lag",
    "lag_months": 134,
}
```

The whole point of bitemporality is that revision is information arriving. The lag-class column specifies *when* that information arrived relative to the period it changed. That is enough to prioritize review, separate short-lived corrections from long historical rewrites, and decide where release-note evidence is needed before making causal claims.

---

## The whole argument, in five lines

1. Revisions have three observable lag windows: **short lag** (≤ 3 months), **medium lag** (4–60), and **long lag** (> 60).
2. Lag can support a hypothesis about cause, but it does not prove cause without source documentation.
3. Each lag class has a different risk profile: short-lag changes are fresh corrections, medium-lag changes often reflect re-estimation, and long-lag changes rewrite history.
4. The fix is one column — **`revision_lag_class`** — carried alongside every revised value in the as-of join output.
5. A consumer that does not care about the lag class ignores it; a consumer that does has exactly what it needs to triage.

The receipts are already in the data. The lag is free to compute. The classification is a dictionary lookup. There is no excuse for treating a long-lag rewrite of a month eight years ago the same as a correction to last month — except that the column has not been written yet.

---

*Part 1: [The Two Clocks](./the-two-clocks-bitemporal-time-series.md). Part 2: [Backtesting Without Cheating](./backtesting-without-cheating-bitemporal-asof.md). Part 3: [Reserves Have Two Clocks](./reserves-have-two-clocks-bitemporal-wells.md). Part 5: [The Cascade](./the-cascade-when-one-revision-becomes-ten.md).*

*Code and data: the [`bitemporal-time-series`](.) repo. Real BLS vintages, Philadelphia Fed RTDSM vintage matrices, revision taxonomy, tests.*
