"""Tests for the leak auditor and attestation (Polars oracle + Rust CLI)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import polars as pl
import pytest

from bitemporal.audit import (
    attestation_json,
    audit_features,
    build_attestation,
    format_report,
    load_audit_frame,
    normalize_audit_frame,
)
from bitemporal.panel import load_unrate_panel

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample_backtest.csv"
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def series():
    return load_unrate_panel(prefer_full=False).series


def test_example_csv_exists():
    assert EXAMPLE.exists()


def test_normalize_accepts_aliases():
    raw = pl.DataFrame(
        {
            "asof": ["2018-06-01"],
            "obs_date": ["2017-09-01"],
            "feature_value": [4.3],
            "label": [1],
        }
    )
    norm = normalize_audit_frame(raw)
    assert list(norm.columns[:3]) == ["decision_date", "period", "used_value"]
    assert "outcome" in norm.columns


def test_normalize_requires_core_columns():
    with pytest.raises(ValueError):
        normalize_audit_frame(pl.DataFrame({"foo": [1], "bar": [2]}))


def test_audit_flags_revised_and_impossible(series):
    df = load_audit_frame(EXAMPLE)
    result = audit_features(series, df, threshold=4.8)
    assert result.n_rows == 16
    assert result.n_impossible == 3
    assert result.n_revised == 11
    assert result.n_ok == 2
    assert not result.passed
    assert result.premature_triggers == 2
    assert result.revised_dependent_trades <= result.profitable_trades
    assert result.mean_abs_leak == pytest.approx(1.1 / 13, abs=1e-9)
    assert result.max_abs_leak == pytest.approx(0.1, abs=1e-9)


def test_audit_clean_table_passes(series):
    rows = []
    for period, kd in [("2017-09-01", "2018-06-01"), ("2020-04-01", "2020-06-01")]:
        ak = series.as_of(period, kd)
        rows.append({"decision_date": kd, "period": period, "used_value": ak})
    result = audit_features(series, normalize_audit_frame(pl.DataFrame(rows)))
    assert result.n_impossible == 0
    assert result.n_revised == 0
    assert result.passed


def test_attestation_is_valid_json(series, tmp_path):
    df = load_audit_frame(EXAMPLE)
    result = audit_features(series, df, threshold=4.8)
    att = build_attestation(
        result,
        input_path=EXAMPLE,
        panel_source="demo",
        panel_path=None,
        panel_n_vintages=5,
    )
    text = attestation_json(att)
    parsed = json.loads(text)
    assert parsed["as_known_certified"] is False
    assert parsed["verdict"] == "FAIL"
    assert parsed["input"]["sha256"]
    assert parsed["knowledge_time_check"]["impossible_features"] == 3


def test_format_report_contains_verdict(series):
    df = load_audit_frame(EXAMPLE)
    result = audit_features(series, df, threshold=4.8)
    report = format_report(result, panel_label="demo")
    assert "LEAK AUDIT" in report
    assert "VERDICT" in report


def test_cli_audit_strict_exit(tmp_path):
    """Default CLI routes to the Rust binary."""
    attest = tmp_path / "att.json"
    env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
    proc = subprocess.run(
        [
            sys.executable, "-m", "bitemporal.cli", "audit",
            str(EXAMPLE), "--demo", "--threshold", "4.8",
            "--attest", str(attest), "--strict",
        ],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    parsed = json.loads(attest.read_text())
    assert parsed["verdict"] == "FAIL"


def test_cli_audit_json():
    env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "bitemporal.cli", "audit", str(EXAMPLE), "--demo", "--json"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    parsed = json.loads(proc.stdout)
    assert parsed["tool"] == "bitemporal-audit"
