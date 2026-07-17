# The Preliminary Estimate Is Not the Number

When the BLS releases the unemployment rate, the number on the press release is a point estimate. It occupies one cell on a spreadsheet. It feeds one row in a model. It shows up on one line of a policy memo.

It is not the number. It is one published belief. Historical revisions describe the distribution of ways that belief may later change — sometimes symmetrically, sometimes with bias, sometimes with a long tail that only appears after benchmarks and methodology updates arrive.

The code in `vintage_ensemble.py` operationalizes this idea. It takes the historical revision record of a series and uses it to build an empirical revision interval around any preliminary value — the operational role people often expect from a confidence interval, built from the historical distribution of first-to-latest revisions rather than from a parametric model of an unknown parameter.

---

## The ensemble idea

A vintage ensemble uses the historical sequence of published values to measure how estimates changed as new information arrived. For each period, calculate the difference between the first published value and the latest available value. Across all historical periods, those differences form the first-to-latest revision distribution. An empirical revision interval applies the quantiles of that distribution to a new preliminary estimate:

```
lower = preliminary + q₀.₀₂₅ (of all historical revision deltas)
upper = preliminary + q₀.₉₇₅ (of all historical revision deltas)
```

This requires no distributional assumptions. It asks only: what has this series historically done?

The demonstration panel contains five publication vintages covering 26 monthly periods with measurable first-to-latest revisions. The richer benchmark now comes from the Philadelphia Fed RTDSM corpus: six macro panels, hundreds of vintages, and 43,113 revision events.

---

## The coverage backtest

A revision interval isn't useful unless it is calibrated. A 95% interval should contain the eventual latest available value 95% of the time. More is over-conservative (too wide to be useful); less is under-conservative (false confidence).

The function `VintageEnsemble.coverage_rate(level)` runs this diagnostic. On the demonstration panel:

```
n_tested:  26
n_covered: 26
coverage:  1.000
interval width:  [-0.10, +0.10] pp
```

The in-sample coverage is 100%. The 100% result provides little evidence of calibration because the interval and the evaluation use the same small sample. The interval uses ±0.1 pp because ±0.1 is the only revision magnitude observed in this panel — and so every revised period's latest available value naturally falls within ±0.1 of its first release.

The meaningful calibration test requires out-of-sample evaluation: estimate the revision distribution from earlier observation periods, then evaluate coverage on later periods. No period should contribute to both sets. On five vintages, we can demonstrate the machinery; we cannot stress-test the calibration.

RTDSM gives the first diagnostic stress test. Using the current `VintageEnsemble` implementation, which builds the interval from **event-level** revision deltas and evaluates on the same corpus, payrolls and inflation under-cover first-to-latest revisions:

```
series      n_tested  q_low    q_high   coverage
payrolls        1044  -258.0   +349.6    52.97%
inflation        681  -0.248   +0.252    84.43%
```

That is not a failure of bitemporality; it is the diagnostic result we needed. Event-level deltas answer "how big is the next revision?" First-to-latest intervals answer "how far can the preliminary estimate end up from the latest value?" For slow-learning series, those are different distributions. The 52.97% payroll result should not be sold as out-of-sample calibration. It proves a narrower point: next-revision deltas do not calibrate first-to-latest uncertainty. A production ensemble should be horizon-aware: next-release, one-year-later, and latest-available intervals should be estimated and tested on temporal splits.

---

## What the fan chart shows

Figure 9 shows the five-year window from 2013 to 2018, visible from three knowledge dates — the 2018 first release, the 2020 revision, and the 2025 latest available. The gray band is the empirical 95% revision interval: ±0.1 pp around the 2018 preliminary estimate.

All subsequent vintages in the panel fell inside that band. That is a historical statement about this series, not a guarantee about future revisions. In this window, first-to-latest changes never exceeded 0.1 percentage points. That scale was unlikely to alter conclusions based on broad movements in unemployment, though it could still matter near a decision threshold. What it does not show is that a model trained on preliminary data is free of systematic error; revision magnitude and model bias are different problems.

The band is narrow enough to be useful and honest enough to be real — within the limits of the sample that produced it. The RTDSM results above are the warning label: if the series accumulates revisions over many vintages, the next-revision band can be much narrower than the eventual first-to-latest uncertainty.

---

## Uncertainty beside the point estimate

`VintageEnsemble.ensemble_snapshot(knowledge_date)` extends the idea to the full series. Instead of a point-in-time snapshot, it returns every period with a point estimate and bounds:

```
period      point_estimate  lower  upper
2017-09-01  4.2             4.1    4.3
2017-10-01  4.2             4.1    4.3
2017-11-01  4.1             4.0    4.2
...
```

That is the conceptual payoff: uncertainty belongs beside every point estimate. A trading model, a policy document, or a risk report can decide how to handle the band. The two-clock model gives point-in-time correctness; the ensemble adds the epistemic layer. Together they answer both questions: "what did we know on this date?" and "how uncertain was that belief, given how this series has historically revised?"

```python
from bitemporal import BitemporalSeries
from bitemporal.vintage_ensemble import VintageEnsemble

from bitemporal.panel import load_unrate_panel
from bitemporal.rtdsm import load_rtdsm_panel

s  = load_unrate_panel(prefer_full=True).series
ve = VintageEnsemble(s)

snap = ve.ensemble_snapshot("2018-02-02")
print(snap.tail())

cr = ve.coverage_rate(level=0.95)
print(f"Coverage: {cr['coverage']:.1%} ({cr['n_covered']}/{cr['n_tested']})")

payrolls = load_rtdsm_panel("payrolls")
print(VintageEnsemble(payrolls).coverage_rate(level=0.95))
```

---

## Where the revision interval can fail

This analysis works well for a series like BLS unemployment because the revision distribution is tightly bounded. The situation is more complex for series where:

1. **Revisions are unbounded.** Corporate earnings restatements, oil reserve write-downs, and census population estimates can revise by 5%, 30%, or 100%. The empirical revision interval for those series would be wide — correctly.

2. **The revision distribution is non-stationary.** A series that revised by ±0.1 pp from 1990 to 2010 and by ±0.5 pp from 2010 to 2020 should use a rolling window for the interval, not the full history.

3. **The vintage depth varies by period.** A newly published period has been observed once; a period published ten years ago has been observed hundreds of times. The uncertainty should be higher for the former. `VintageEnsemble` treats all periods equally; a production system should weight by vintage depth.

These limitations mark the frontier of the problem. The machinery in `vintage_ensemble.py` handles the common case and provides a foundation for the extensions.

Source: [`vintage_ensemble.py`](../src/bitemporal/vintage_ensemble.py) | [`tests/test_vintage_ensemble.py`](../tests/test_vintage_ensemble.py)
