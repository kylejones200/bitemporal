"""
test_revision_taxonomy.py -- Polars API
"""

from __future__ import annotations

from datetime import date

import polars as pl

from bitemporal import BitemporalSeries
from bitemporal.revision_taxonomy import classify_revision, revision_signature


def _toy() -> BitemporalSeries:
    # 2018-01: stable across both vintages (no revision)
    # 2014-04: 6.3 -> 6.2 (long-lag revision)
    df = pl.DataFrame(
        {
            "period": [
                "2018-01-01",
                "2018-01-01",
                "2014-04-01",
                "2014-04-01",
            ],
            "vintage_date": [
                "2018-03-01",
                "2025-07-01",
                "2018-03-01",
                "2025-07-01",
            ],
            "unrate": [4.0, 4.0, 6.3, 6.2],
        }
    )
    df.write_csv("/tmp/_toy_tax.csv")
    return BitemporalSeries.from_csv("/tmp/_toy_tax.csv")


def test_classify_revision_detects_changed_periods():
    s = _toy()
    result = classify_revision(s, "2018-03-01", "2025-07-01")
    assert result.height == 1
    assert result["period"][0] == date(2014, 4, 1)
    assert abs(float(result["delta"][0]) - (-0.1)) < 1e-6


def test_unchanged_period_is_excluded():
    s = _toy()
    result = classify_revision(s, "2018-03-01", "2025-07-01")
    periods = result["period"].to_list()
    assert date(2018, 1, 1) not in periods


def test_classify_assigns_long_lag_for_old_revision():
    s = _toy()
    result = classify_revision(s, "2018-03-01", "2025-07-01")
    # 2014-04 revised with vintage 2025-07: lag ~134 months -> long_lag
    assert result["revision_lag_class"][0] == "long_lag"
    assert int(result["lag_months"][0]) > 60


def test_medium_lag_class():
    df = pl.DataFrame(
        {
            "period": ["2019-06-01", "2019-06-01"],
            "vintage_date": ["2020-01-01", "2022-01-01"],
            "unrate": [3.6, 3.7],
        }
    )
    df.write_csv("/tmp/_toy_seasonal.csv")
    s = BitemporalSeries.from_csv("/tmp/_toy_seasonal.csv")
    result = classify_revision(s, "2020-01-01", "2022-01-01")
    # lag = (2022-01) - (2019-06) = 31 months -> medium_lag
    assert result.height == 1
    assert result["revision_lag_class"][0] == "medium_lag"


def test_no_revision_returns_empty_frame():
    df = pl.DataFrame(
        {
            "period": ["2020-01-01", "2020-01-01"],
            "vintage_date": ["2021-01-01", "2022-01-01"],
            "unrate": [5.0, 5.0],
        }
    )
    df.write_csv("/tmp/_toy_norev.csv")
    s = BitemporalSeries.from_csv("/tmp/_toy_norev.csv")
    result = classify_revision(s, "2021-01-01", "2022-01-01")
    assert result.height == 0


def test_revision_signature_covers_all_vintage_pairs():
    s = _toy()
    sig = revision_signature(s)
    assert "vintage_pair" in sig.columns
    # One pair: 2018-03-01 -> 2025-07-01
    assert sig["vintage_pair"].n_unique() == 1
    assert sig.height == 1
