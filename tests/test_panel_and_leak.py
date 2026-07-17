"""Tests for panel loading and leak scoring."""

from __future__ import annotations

import pandas as pd
import pytest

from bitemporal.asof_backtest import leak_score
from bitemporal.cli import main
from bitemporal.panel import (
    demo_panel_path,
    load_unrate_panel,
    series_from_frame,
)


def test_load_demo_panel():
    panel = load_unrate_panel(prefer_full=False)
    assert panel.source == "demo"
    assert panel.n_vintages >= 3
    assert panel.path == demo_panel_path()


def test_series_from_frame_accepts_value_column():
    df = pd.DataFrame(
        {
            "period": ["2020-04-01", "2020-04-01"],
            "vintage_date": ["2020-05-08", "2025-07-03"],
            "value": [14.7, 14.8],
        }
    )
    s = series_from_frame(df)
    assert s.as_of("2020-04-01", "2020-06-01") == 14.7
    assert s.as_of("2020-04-01", "2025-12-01") == 14.8


def test_leak_score_on_demo_panel():
    panel = load_unrate_panel(prefer_full=False)
    score = leak_score(panel.series, early_vintage="2018-02-02", late_vintage="2025-07-03")
    assert score["n_periods"] > 0
    assert score["leak_score_pp"] >= 0
    assert score["max_abs_leak_pp"] >= score["leak_score_pp"]
    assert "sahm_flips" in score


def test_leak_score_requires_ordered_vintages():
    panel = load_unrate_panel(prefer_full=False)
    with pytest.raises(ValueError):
        leak_score(panel.series, early_vintage="2025-07-03", late_vintage="2018-02-02")


def test_cli_leak_json(capsys):
    code = main(["leak", "--demo", "--json"])
    assert code == 0
    out = capsys.readouterr().out
    assert "leak_score_pp" in out
    assert "panel" in out


def test_cli_leak_text(capsys):
    code = main(["leak", "--demo"])
    assert code == 0
    out = capsys.readouterr().out
    assert "LEAK SCORE" in out
