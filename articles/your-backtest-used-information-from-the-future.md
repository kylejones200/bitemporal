# Your Backtest Used Information From the Future

*A bitemporal audit found impossible features, premature signals, and revision-dependent profit.*

---

Most look-ahead bias is invisible because the backtest still looks normal. The code runs. The chart slopes up. The metric improves. Nothing in a standard historical CSV tells you whether a value existed on the date your model pretended to use it.

So the audit has to ask a different question:

> For every decision in this backtest, what value was actually knowable on that date?

Run the auditor against the sample backtest:

```bash
bitemporal audit examples/sample_backtest.csv --demo --threshold 4.8
```

It fails:

```text
Your backtest used 14 values that were unavailable or revised after prediction time.
  impossible features   3  (not yet published)
  revised features      11  (used the future value)

Reported accuracy:  93.75%
As-known accuracy:  81.25%

86% of profitable decisions depended on revised or unavailable data (6/7).
2 triggers fired before the underlying data was published.

VERDICT: FAIL — used future information
```

That is the whole product wedge. Not "bitemporal data is philosophically cleaner." Not "historical datasets revise." A concrete backtest used values that did not exist yet, and the reported metric fell when the analysis was replayed through the knowledge clock.

---

## What failed

The input is ordinary: one row per decision, with the date the decision was made, the observation period the feature refers to, the value the pipeline used, and optionally the realized outcome.

```text
decision_date,period,used_value,outcome
2018-03-01,2017-09-01,4.3,1
2020-04-01,2020-04-01,14.8,1
...
```

The auditor reconstructs the as-known value:

```python
as_known_value = series.as_of(period, decision_date)
```

Then each row gets one of three statuses:

```text
ok           the used value matched what was knowable
revised      the row used a later value
impossible   the feature had not been published yet
```

The distinction matters. A revised feature is hindsight. An impossible feature is worse: it is a feature from a release that had not happened when the decision supposedly fired.

---

## Why the metric changed

The reported backtest used `used_value`, which is what the historical file contained when the analysis was run. The as-known replay replaces that with the value available on each `decision_date`.

That changes two things.

First, the metric changes:

```text
Reported accuracy:  93.75%
As-known accuracy:  81.25%
```

Second, the profitable decisions stop looking independent of the leak:

```text
86% of profitable decisions depended on revised or unavailable data (6/7).
```

That does not prove the strategy has no value. It proves the reported backtest did not measure the strategy cleanly. It measured the strategy plus future information.

---

## The attestation

The audit can emit a machine-readable record:

```bash
bitemporal audit my_backtest.csv --threshold 0.5 \
    --attest attestation.json --detail rows.csv --strict
```

The attestation records the input hash, panel source, number of vintages, leakage counts, metric deltas, and final verdict. `--strict` exits non-zero on failure, so the same check can gate CI, model validation, or investment committee evidence.

```json
{
  "as_known_certified": false,
  "verdict": "FAIL",
  "method": "as_of(period, decision_date) reconstruction over bitemporal panel",
  "knowledge_time_check": {
    "impossible_features": 3,
    "revised_features": 11,
    "clean_features": 2
  }
}
```

The point is not the JSON shape. The point is that "this backtest did not use future information" becomes an auditable claim instead of a notebook convention.

---

## Why bitemporality is the necessary substrate

A normal table can tell you the latest value for a period. It cannot tell you whether that value existed on the decision date.

A bitemporal table stores both clocks:

```text
period         what the value describes
vintage_date   when that value became knowable
value          what was known
```

With those three columns, the audit is mechanical. For each decision row, filter to `period` and `vintage_date <= decision_date`, then take the latest surviving vintage. If nothing survives, the feature was impossible. If the surviving value differs from the used value, the backtest leaked a revision.

Without those columns, the audit cannot be run. You can believe your backtest was point-in-time correct. You cannot prove it.

---

## The real use case

The sample uses unemployment because the public vintage history is easy to inspect. The same failure mode appears anywhere data arrives late or gets revised:

- A macro strategy reads revised employment or inflation data.
- A credit model uses restated financials as if they were known at origination.
- A production optimizer trains on reconciled sensor and allocation data.
- A reserves model validates against estimates that were corrected after the booking decision.

Every one of those systems needs the same audit: replay the decision through the data as it was known at the time, compare the metric, and fail the build if future information was used.

The backtest did not merely need a better join. It needed a receipt.

---

*Related: [Backtesting Without Cheating](./backtesting-without-cheating-bitemporal-asof.md), [The Two Clocks](./the-two-clocks-bitemporal-time-series.md).*
