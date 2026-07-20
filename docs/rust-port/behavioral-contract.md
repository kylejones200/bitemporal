# Bitemporal Audit Engine — Behavioral Contract

This document freezes the behavior of the **Python** implementation
(`src/bitemporal/audit.py`, `src/bitemporal/series.py`,
`src/bitemporal/panel.py`, `src/bitemporal/cli.py`) as the authoritative
specification for the native Rust port.

**Rule:** where this task description and the Python code disagree, the Python
code wins. Intentional differences are listed at the bottom under
"Accepted differences".

The reference commit hash of the sample and demo panel:

```
examples/sample_backtest.csv   sha256 = bbf973173a3aecd8ca01c07a249ed501f6410f1cd53caf3971b13565c5be1d6e
data/unrate_vintages.csv       sha256 = c02114ec9e3eabeeaba9d6b5326570b1e462e78e81bfbcc1fce026a109c31db6
```

---

## 1. Required input columns

The audit input (predictions/features CSV) is normalized by
`normalize_audit_frame`. Three canonical columns are **required**:

- `decision_date`
- `period`
- `used_value`

If any of the three cannot be resolved from the header aliases, Python raises
`ValueError`:

```
audit table needs decision_date, period, and used_value columns (got [...])
```

Two columns are **optional**:

- `outcome`
- `prediction`

## 2. Accepted aliases

Header names are matched **case-insensitively** after `str.lower().strip()`.
The **first** alias present in each tuple (in listed order) wins. There is **no
ambiguity error** — priority order resolves collisions. If two raw headers
lower-case to the same string, the last column in the frame wins (Python dict
comprehension `{c.lower().strip(): c for c in columns}`).

| Canonical       | Aliases (priority order)                              |
|-----------------|-------------------------------------------------------|
| `decision_date` | `decision_date`, `decision`, `asof`, `as_of`, `knowledge_date` |
| `period`        | `period`, `obs_date`, `valid_date`, `date`            |
| `used_value`    | `used_value`, `value`, `feature_value`, `feature`     |
| `outcome`       | `outcome`, `label`, `target`, `y`                     |
| `prediction`    | `prediction`, `signal`, `score`, `pred`               |

Panel columns (`series_from_frame` / `series_from_csv`): `period` and
`vintage_date` are required (case-insensitive). The value column is the first
present among: `unrate`, `value`, `production_boe`, `proved_reserves_bn_boe`.

## 3. Date parsing rules

- Audit `decision_date` and `period`: `pd.to_datetime(...)` with default
  `errors="raise"`. An unparseable date **aborts** the run with a non-zero exit.
- Panel `period` and `vintage_date`: same, `pd.to_datetime`.
- All bundled data uses ISO `YYYY-MM-DD`. The Rust port parses `YYYY-MM-DD`
  and `YYYY-MM-DD[ T]HH:MM:SS` (time truncated to the date), matching all
  bundled fixtures. Broader pandas format inference is **not** reproduced (see
  accepted differences).

## 4. Numeric parsing rules

- `used_value`, `outcome`, `prediction`: `pd.to_numeric(..., errors="coerce")`.
  Unparseable numeric cells become `NaN` (not an error).
- Panel value column: `pd.to_numeric(..., errors="coerce")`, then rows with
  `NaN` value are **dropped** (`dropna(subset=["value"])`).

## 5. Missing-value behavior

- A `used_value` that coerces to `NaN` is retained. In status classification
  `abs(NaN - ak) > tol` is `False`, so such a row is classified **`ok`** (clean)
  when the panel value exists, and its leak is `NaN` and excluded from
  leak statistics.
- A `NaN` outcome row is excluded from accuracy counts and AUC.
- A missing panel period / no eligible vintage yields `as_known_value = None`.

## 6. As-of lookup semantics

`BitemporalSeries.as_of(period, knowledge_date)`:

1. Filter panel rows where `row.period == period` **and**
   `row.vintage_date <= knowledge_date`.
2. If none, return `None`.
3. Otherwise return the `value` of the row with the **maximum** `vintage_date`.

The panel is de-duplicated on `(period, vintage_date)` keeping the **last**
occurrence after a sort by `(period, vintage_date)`, so `vintage_date` is unique
per period. The Rust port indexes the panel as
`HashMap<period, Vec<VersionedValue>>` with each vector sorted ascending by
`knowledge_date`, and finds the rightmost version with
`knowledge_date <= decision_date` via binary search — equivalent to the pandas
`idxmax` selection.

**Duplicate resolution:** `(period, vintage_date)` duplicates keep the
last-seen value in input order (stable "keep last"). See accepted differences
about pandas' unspecified tie order.

## 7. Float comparison tolerance

- Revision detection uses absolute tolerance `tol = 1e-9`:
  `abs(used_value - as_known_value) > tol` → revised.
- Per-row `leak = round(used_value - as_known_value, 6)` (Python `round`,
  round-half-to-even). Leak values only feed `mean_abs_leak` / `max_abs_leak`.
- The Rust port provides one `values_equal(a, b, tol)` helper and a
  `round_half_even(x, 6)` helper. On all bundled/fixture data the values are far
  from a 6th-decimal half-boundary, so round-half-even and round-half-away agree.

## 8. Impossible-feature classification

`as_known_value is None` (no eligible vintage / missing period) → status
`impossible`. Counted in `n_impossible`.

## 9. Revised-feature classification

`as_known_value` exists **and** `abs(used_value - as_known_value) > 1e-9` →
status `revised`. Counted in `n_revised`. Otherwise (value exists and within
tolerance, including the `NaN` used_value case) → status `ok` / clean
(`n_ok`).

## 10. Premature-trigger logic (requires `--threshold`)

With a threshold, a per-row boolean `fires(v)` is:

- `None` if `v` is `None`/`NaN`
- else `v >= threshold` (default) or `v <= threshold` when `--lower-triggers`.

`reported_fire[i] = bool(fires(used_value[i]))` (so `None -> False`).
`premature_triggers = count of rows where reported_fire is True AND
as_known_value is None/NaN`. When no threshold is given,
`premature_triggers = None`.

## 11. Reported-metric logic (accuracy, requires `--threshold` + `outcome`)

- `rep_correct = count(i : not isna(outcome[i]) and int(reported_fire[i]) == int(outcome[i]))`
- `n_lab = count(i : not isna(outcome[i]))`
- `reported_accuracy = rep_correct / n_lab` if `n_lab > 0` else `None`.

## 12. As-known-metric logic (accuracy)

For each row with a non-NaN outcome:
`decision = fires(as_known_value)`; if `fires` is `None` (value unavailable),
`decision = False` ("can't act -> no trigger"). Then
`as_known_accuracy = correct / n` over those rows.

## 13. Profitable-decision logic (requires `--threshold` + `outcome`)

- `profitable_trades = count(i : reported_fire[i] AND not isna(outcome[i]) AND int(outcome[i]) == 1)`
- `revised_dependent_trades = count(those i where status[i] in {revised, impossible})`

Report share: `_pct(revised_dependent, profitable)` = `100 * n / d`
(`0.0` if `d` truthy but `n` falsy; `None` if `d` is falsy). Rendered `{:.0f}%`.

## 14. AUC logic (dependency-free Mann-Whitney U, ties averaged)

`_auc(scores, labels)`:

1. Build `pairs = [(float(s), float(l)) for s,l in zip(scores, labels) if s is
   not None and not isna(s) and not isna(l)]`.
2. `pos = [s for s,l in pairs if l == 1]`, `neg = [s for s,l in pairs if l == 0]`.
3. If `len(pos) == 0 or len(neg) == 0` → return `None`.
4. `ordered = sorted(all pair scores)`. Compute **average ranks** (1-indexed)
   for tied score values over **all** pairs (including labels not in {0,1}).
5. `auc = (sum(rank[s] for s in pos) - n_pos*(n_pos+1)/2) / (n_pos * n_neg)`.

Score selection:

- If a `prediction` column exists: reported and as-known scores are **both** the
  prediction column (prediction is fixed, not reconstructed).
- Else: reported scores = `used_value`; as-known scores = `as_known_value`
  (`None` where unavailable → excluded from AUC).

AUC is only computed when an `outcome` column exists.

Explicit edge cases (all return `None` for AUC): no rows, one class only,
missing outcomes leaving one class, all excluded. All scores tied → defined
(0.5-type value from averaged ranks). Non-binary outcomes: labels other than
0/1 are excluded from `pos`/`neg` but still ranked.

## 15. Verdict logic

`passed = (n_impossible == 0 and n_revised == 0)`.
`verdict = "PASS"` if passed else `"FAIL"`.
`as_known_certified = passed`.

## 16. Strict exit codes

- `0` — audit ran; either PASS, or FAIL without `--strict`.
- `2` — audit ran and verdict is FAIL **and** `--strict`.
- other non-zero — malformed input, missing file, parse failure, internal error
  (Python surfaces these as exceptions / `SystemExit`).

A FAIL audit is a valid result, not an internal error.

## 17. Attestation fields (schema, exact key order)

`build_attestation` returns a dict serialized with
`json.dumps(indent=2, default=str)`:

```
as_known_certified   bool
verdict              "PASS" | "FAIL"
tool                 "bitemporal-audit"
tool_version         "0.1.0"
generated_at         ISO-8601 UTC timestamp   (NON-DETERMINISTIC)
method               "as_of(period, decision_date) reconstruction over bitemporal panel"
input:
  path               str | null
  sha256             hex str | null
  n_rows             int
panel:
  source             str
  path               str | null
  sha256             hex str | null
  n_vintages         int | null
knowledge_time_check:
  impossible_features int
  revised_features    int
  clean_features      int
  mean_abs_leak       float
  max_abs_leak        float
  premature_triggers  int | null
metrics:
  reported_auc            float | null
  as_known_auc            float | null
  auc_delta               float | null
  reported_accuracy       float | null
  as_known_accuracy       float | null
  profitable_trades       int | null
  revised_dependent_trades int | null
```

The Rust port adds a `schema_version: "1.0"` field (new; did not exist in
Python) as the first key. No existing field is renamed. `generated_at` is
excluded from semantic parity comparison. Metric floats are stored **raw**
(unrounded); `mean_abs_leak`/`max_abs_leak` are stored raw. Undefined metrics
serialize as JSON `null`. `NaN`/`Infinity` are never emitted (they map to
`null`). Negative zero is normalized to `0.0`.

## 18. Hashing behavior

`_sha256_file(path)` streams the file in 64 KiB chunks and returns the lower-hex
SHA-256 of the **raw bytes**. On `OSError` it returns `None` (no path → `None`).
The Rust port streams the same raw bytes and produces identical hashes.

## 19. Output formatting

`format_report(result, panel_label)` produces (exact text, em-dash `—` in
verdict):

```
============================================================
  BITEMPORAL LEAK AUDIT
  panel: <label>
============================================================

Your backtest used {impossible+revised:,} values that were unavailable or revised after prediction time.
  rows audited          {n_rows:,}
  impossible features   {n_impossible:,}  (not yet published)
  revised features      {n_revised:,}  (used the future value)
  clean                 {n_ok:,}
  mean |leak|           {mean_abs_leak:.4f}       (only if max_abs_leak != 0)
  max  |leak|           {max_abs_leak:.4f}        (only if max_abs_leak != 0)

Reported AUC:  {reported_auc:.2f}                 (block only if either AUC set)
As-known AUC:  {as_known_auc:.2f}
  overstated by {auc_delta:+.2f} AUC             (only if auc_delta set)

Reported accuracy:  {reported_accuracy:.2%}       (block only if reported_accuracy set)
As-known accuracy:  {as_known_accuracy:.2%}       (only if as_known_accuracy set)

{share:.0f}% of profitable decisions depended on revised or unavailable data ({revised_dep}/{profitable}).   (only if profitable_trades truthy)
{premature_triggers} triggers fired before the underlying data was published.   (only if premature_triggers is not None)

VERDICT: PASS — As-Known consistent | FAIL — used future information
============================================================
```

`{:,}` = thousands separators. `{:.2%}` multiplies by 100 and appends `%` with
2 decimals. Human output → **stdout**. Errors → **stderr**.

With `--json`, only the attestation JSON is printed to stdout (no report).

## 20. Error behavior

- Missing input file, missing panel file → error to stderr, non-zero exit.
- Unresolvable required columns → `ValueError` message, non-zero exit.
- Unparseable date → error, non-zero exit.
- Unparseable numeric in `used_value`/`outcome`/`prediction` → coerced to `NaN`
  (**not** an error).

## 21. CLI contract

```
bitemporal audit <input> [--panel PATH] [--demo] [--threshold T]
                         [--lower-triggers] [--attest PATH] [--detail PATH]
                         [--strict] [--json]
```

- `<input>` is a positional argument. The Rust port **additionally** accepts
  `--predictions PATH` as an alias for the positional (additive; the positional
  still works). Supplying both is an error.
- Panel resolution (audit never triggers network):
  - `--panel PATH` → source `explicit`, path as given (CSV; `.parquet` behind a
    feature flag).
  - else if not `--demo`: `data/unrate_vintages_full.csv` if it exists (source
    `full_cache`), else an on-disk ALFRED cache (source `alfred`), else the demo.
  - else / fallback: `data/unrate_vintages.csv` (source `demo`, absolute path).
- Defaults: `--threshold` = none, triggers fire on `>=`.

---

## Accepted differences (Rust port vs Python)

1. **`--predictions` alias** added for the positional input (additive; nothing
   removed). Supplying both `<input>` and `--predictions` is an error.
2. **`schema_version: "1.0"`** added as the first attestation key. No Python
   field renamed or removed.
3. **Date parsing** covers ISO date and ISO datetime only, not pandas' full
   format inference. All bundled data and fixtures are ISO dates.
4. **Ambiguity errors**: the task suggests erroring on ambiguous aliases; Python
   resolves by priority order and does not error. The port matches Python
   (priority order, no ambiguity error) to preserve parity.
5. **Parquet** panels are gated behind a non-default `parquet` cargo feature.
   The default audit path and all parity fixtures use CSV.
6. The **primary-outcome** command in the task omits `--threshold`, but the
   accuracy / trigger / profitable metrics it shows require `--threshold 4.8`
   (as documented in the README example). The port preserves Python: with no
   threshold those metrics are `null` and their report lines are omitted. Exact
   reproduction of the full shown output uses `--threshold 4.8`.
7. `generated_at` is non-deterministic and excluded from semantic parity.
   `panel.path` is machine/invocation dependent (absolute for `--demo`, as-given
   for `--panel`); the parity harness runs identical args through both engines.
