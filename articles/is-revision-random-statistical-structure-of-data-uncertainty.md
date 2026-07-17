# Is Revision Random? The Statistical Structure of Data Uncertainty

The BLS releases the U.S. unemployment rate on the first Friday of every month. The number that lands on screens across trading desks, policy offices, and newsrooms is presented as a fact. But every economist who has worked with vintages of this data knows it isn't. It's a preliminary estimate — a best belief as of today, subject to revision.

The question nobody asks loudly enough is whether those revisions have structure.

If revisions are random, preliminary data is an unbiased estimator of the eventual final value. You can use it as-is, knowing that errors will wash out in expectation. But if revisions are structured — systematically positive, autocorrelated, or varying by lag — then every model trained on as-reported data carries a latent bias that compounds quietly over time.

The code in `revision_stats.py` runs three exploratory diagnostics against the revision record: a normality test on the distribution, a directional bias test, and a Ljung-Box autocorrelation test.

Exploratory matters. Revision events are not automatically independent observations. Multiple vintages for one period share the same underlying estimate, and a benchmark revision can move many adjacent periods at once. That dependence limits what the p-values can prove.

---

## What the revision distribution looks like

The function `revision_distribution(series)` collects every signed delta across all vintage pairs and fits a Gaussian to the result. On the small UNRATE demonstration panel:

- **n = 26 revision events**
- **mean = +0.0154 pp** — a slight upward tilt
- **std = 0.0988 pp**
- **Gaussian fit:** μ = +0.0154, σ = 0.0988
- **Normality test:** stat = 68.19, **p < 0.0001**

The normality test rejects the Gaussian model emphatically. That isn't surprising once you look at the data: every single revision in this panel is either +0.1 or −0.1. No revision is larger; no revision is smaller. The distribution isn't bell-shaped — it's a two-point mass.

This is the BLS reporting precision boundary. The unemployment rate is published to one decimal place. A revision can only occur when the true rate crosses a 0.1pp threshold. The Gaussian overlay in fig8 is a mathematical fit to a distribution that is fundamentally discrete; it shows what we'd expect if this were a continuous process, and the data refuses to cooperate.

The scientific finding: **the revision distribution for BLS unemployment is not governed by statistical noise. It is governed by measurement precision.** This is actually a good result. It means the preliminary number is always within 0.1pp of the final value. But it also means that conventional confidence intervals (which assume continuous error distributions) need to be interpreted carefully.

---

## Is the direction biased?

The function `directional_bias(series)` runs a two-sided binomial test. The null hypothesis is that positive and negative revisions are equally likely — the sign of a revision is a coin flip.

On our panel:

- 15 revisions were upward
- 11 revisions were downward
- **Binomial p-value = 0.557**

With p = 0.557, we cannot reject the null. The upward tilt in the mean (+0.0154 pp) is not statistically distinguishable from chance with 26 observed revision events. That is a weak diagnostic, not a settled finding about BLS bias, because the events come from a sparse panel with repeated periods and shared vintage shocks.

This is the correct result for a well-designed statistical agency. Systematic directional bias would indicate either a methodological flaw or political pressure on preliminary estimates. Neither is apparent here.

The caveat: detecting a bias of 0.015 pp with 26 observations requires enormous statistical power, and those observations should be designed to be as independent as possible. The repo now includes a better no-key benchmark for that: the Philadelphia Fed RTDSM vintage matrices.

---

## Is there autocorrelation in revisions?

If revisions are serially correlated — if an upward revision to one month makes an upward revision to the next month more likely — then a model trained on revisions can predict the direction of future revisions. That's a much stronger signal than directional bias alone.

The function `revision_autocorrelation(series, max_lag)` runs the Ljung-Box portmanteau test on the sequence of signed revision deltas, ordered by the period they belong to.

On our panel (lags 1–6, max usable given n=26):

| Lag | Ljung-Box stat | p-value |
|-----|---------------|---------|
| 1   | 0.020         | 0.887   |
| 2   | 1.921         | 0.383   |
| 3   | 2.015         | 0.569   |
| 4   | 2.392         | 0.664   |
| 5   | 2.554         | 0.768   |

No lag is significant in this event sequence. That does not prove revisions are independent. It says only that this particular ordering of signed deltas does not show detectable Ljung-Box autocorrelation at these lags.

The cleaner designs are:

1. **First-to-next deltas:** one immediate revision per period.
2. **First-to-latest deltas:** one total revision per period.
3. **One observation per period:** no repeated vintage events for the same underlying month or quarter.
4. **Block bootstrap intervals:** resample by adjacent periods or vintage blocks so benchmark shocks do not masquerade as independent observations.
5. **Separate tests by horizon:** next-release, one-year-later, and latest-available revisions should not be pooled as one distribution.

That redesign is where the article gets interesting. The current code is enough to show that revision deltas are structured; it is not yet enough to publish strong inferential claims.

---

## How to use this in production

The `confidence_band(series, knowledge_date, level)` function packages these findings into an operational tool. For any snapshot date, it returns the current published values with an empirical confidence interval derived from the historical revision distribution:

```python
from bitemporal.revision_stats import confidence_band

band = confidence_band(s, "2018-02-02", level=0.95)
# period, point_estimate, lower, upper
# 2017-09-01   4.2   4.1   4.3
# ...
```

The interval is ±0.1 pp for this dataset — because that is the only revision magnitude we have ever observed. In a richer dataset (with continuous revision distributions), the interval would be tighter or wider depending on the historical volatility of that series.

This is the honest version of "error bars on preliminary data." It doesn't require distributional assumptions. It asks only: given what this series has historically done, how wrong could the current published value be?

---

## The right dataset for this question

Five unemployment vintages are not enough. The findings reported above — no bias, no autocorrelation, discrete ±0.1 distribution — are consistent with a well-behaved BLS series, but they are also consistent with a dataset too small to detect subtle effects.

The proper analysis needs a vintage corpus. The repo now has one from the Philadelphia Fed RTDSM:

```
series                 vintages  revision_events  median_event_delta  q025_event_delta  q975_event_delta
payrolls                    739            11258                1.0            -258.0             349.6
industrial_production       764            18399               -0.1             -30.2               2.0
inflation                   332             1931               -0.01             -0.248             0.252
real_gdp                    243             4361               87.1             -38.1            1574.8
```

The lesson changes. UNRATE's demonstration distribution is discrete because the series is rounded to one decimal place and the captured vintages are sparse. RTDSM shows actual revision structure:

1. **Payroll revisions are wide and asymmetric.** Event deltas span hundreds of thousands of jobs in either direction.
2. **Industrial production has a strong downward historical revision tail** in this vintage corpus.
3. **Inflation is tighter**, but still not a single ±0.1 mass point.
4. **GDP-level revisions mix measurement with definitional and base-year changes**, so large positive level shifts are not noise; they are historical restatements of the scale.

The point is not that one p-value settles the matter. The point is that "revision" is not one distribution. It is a family of distributions whose shape depends on the series, the release process, and the vintage horizon. A production system should compute these diagnostics per source rather than assuming every preliminary estimate is unbiased Gaussian noise.

---

## Code

```python
from bitemporal import BitemporalSeries
from bitemporal.revision_stats import revision_distribution, directional_bias, revision_autocorrelation

from bitemporal.panel import load_unrate_panel
from bitemporal.rtdsm import load_rtdsm_panel

s    = load_unrate_panel(prefer_full=True).series
payrolls = load_rtdsm_panel("payrolls")
dist = revision_distribution(s)
bias = directional_bias(s)
acf  = revision_autocorrelation(s)

payroll_dist = revision_distribution(payrolls)

print(f"Mean revision: {dist['mean']:+.4f} pp")
print(f"Bias p-value:  {bias['p_value']:.4f}")
print(acf)
print(f"Payroll revision events: {payroll_dist['n']:,}")
```

Source: [`revision_stats.py`](../src/bitemporal/revision_stats.py) | [`tests/test_revision_stats.py`](../tests/test_revision_stats.py)
