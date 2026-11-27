"""Tests for bitemporal.learning_velocity (Polars API)."""
import os
from datetime import date

import polars as pl
import pytest

from bitemporal import BitemporalSeries
from bitemporal.reserves import load_shell_reserves
from bitemporal.learning_velocity import (
    compare_domains,
    convergence_curve,
    estate_velocity,
    half_life,
)

HERE = os.path.dirname(__file__)
CSV = os.path.join(HERE, "..", "data", "unrate_vintages.csv")

s = BitemporalSeries.from_csv(CSV)
shell = load_shell_reserves()


def _shell_ye2002() -> BitemporalSeries:
    return BitemporalSeries(
        shell.frame.filter(pl.col("period") == date(2002, 12, 31))
    )


def test_convergence_curve_starts_at_zero():
    curve = convergence_curve(s, "2017-09-01")
    assert curve.height > 0
    assert float(curve["frac"][0]) == 0.0


def test_convergence_curve_ends_at_one():
    curve = convergence_curve(s, "2017-09-01")
    assert abs(float(curve["frac"][-1]) - 1.0) < 1e-6


def test_convergence_curve_first_lag_is_zero():
    curve = convergence_curve(s, "2017-09-01")
    assert int(curve["lag_months"][0]) == 0


def test_convergence_curve_empty_for_unrevised_period():
    # Pick a period that only exists in one vintage value.
    snap = s.snapshot("2018-02-02")
    all_periods = snap["period"].to_list()
    rev = s.revised_periods()["period"].to_list()
    unrevised = [p for p in all_periods if p not in rev]
    if unrevised:
        curve = convergence_curve(s, unrevised[0].isoformat())
        assert curve.height == 0


def test_convergence_curve_shell_has_four_points():
    curve = convergence_curve(_shell_ye2002(), "2002-12-31")
    assert curve.height == 4


def test_convergence_curve_shell_reaches_one():
    curve = convergence_curve(_shell_ye2002(), "2002-12-31")
    assert abs(float(curve["frac"][-1]) - 1.0) < 1e-6


def test_half_life_positive_for_revised_period():
    hl = half_life(s, "2017-09-01")
    assert hl is not None
    assert hl > 0


def test_half_life_none_for_unrevised_period():
    snap = s.snapshot("2018-02-02")
    all_periods = snap["period"].to_list()
    rev = s.revised_periods()["period"].to_list()
    unrevised = [p for p in all_periods if p not in rev]
    if unrevised:
        hl = half_life(s, unrevised[0].isoformat())
        assert hl is None


def test_shell_half_life_under_twelve_months():
    hl = half_life(_shell_ye2002(), "2002-12-31")
    assert hl is not None
    assert hl <= 12


def test_estate_velocity_covers_all_revised_periods():
    ev = estate_velocity(s)
    rev = s.revised_periods()
    assert ev.height == rev.height


def test_estate_velocity_columns():
    ev = estate_velocity(s)
    for col in ["period", "total_revision", "n_revisions", "half_life_months"]:
        assert col in ev.columns


def test_compare_domains_includes_both_labels():
    result = compare_domains(s, shell, labels=["UNRATE", "Shell Reserves"])
    assert set(result["domain"].to_list()) == {"UNRATE", "Shell Reserves"}


def test_compare_domains_shell_faster_than_unrate():
    result = compare_domains(s, shell, labels=["UNRATE", "Shell Reserves"])
    hl_unrate = float(
        result.filter(pl.col("domain") == "UNRATE")["median_half_life"][0]
    )
    hl_shell = float(
        result.filter(pl.col("domain") == "Shell Reserves")["median_half_life"][0]
    )
    assert hl_shell < hl_unrate
