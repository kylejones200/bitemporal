"""Tests for Philadelphia Fed RTDSM ingest."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from bitemporal.rtdsm import (
    BENCHMARK,
    discover_xlsx_url,
    parse_observation_period,
    parse_vintage_header,
    read_rtdsm_xlsx,
    wide_to_tidy,
    write_panel,
)


def test_parse_observation_period_quarter_and_month():
    assert parse_observation_period("1947:Q1") == pd.Timestamp("1947-01-01")
    assert parse_observation_period("1947:Q4") == pd.Timestamp("1947-10-01")
    assert parse_observation_period("1939:01") == pd.Timestamp("1939-01-01")
    assert parse_observation_period("2020:12") == pd.Timestamp("2020-12-01")


def test_parse_vintage_header_quarter_and_month():
    # Mid-month of vintage quarter (Nov for Q4).
    assert parse_vintage_header("ROUTPUT65Q4") == pd.Timestamp("1965-11-15")
    assert parse_vintage_header("ROUTPUT00Q1") == pd.Timestamp("2000-02-15")
    assert parse_vintage_header("EMPLOY64M12") == pd.Timestamp("1964-12-15")
    assert parse_vintage_header("PCPI25M6") == pd.Timestamp("2025-06-15")
    assert pd.isna(parse_vintage_header("DATE"))


def test_wide_to_tidy_melts_matrix():
    wide = pd.DataFrame(
        [
            ["DATE", "ROUTPUT65Q4", "ROUTPUT66Q1"],
            ["1947:Q1", 306.4, 306.4],
            ["1947:Q2", 309.0, 310.0],
            ["1947:Q3", None, 309.6],
        ]
    )
    tidy = wide_to_tidy(wide, series_id="ROUTPUT")
    assert list(tidy.columns) == ["series_id", "period", "vintage_date", "value"]
    assert len(tidy) == 5  # one missing dropped
    assert tidy["series_id"].iloc[0] == "ROUTPUT"
    q2 = tidy[tidy["period"] == pd.Timestamp("1947-04-01")].sort_values("vintage_date")
    assert list(q2["value"]) == [309.0, 310.0]


def test_benchmark_keys():
    keys = {s.key for s in BENCHMARK}
    assert keys >= {
        "real_gdp",
        "nominal_gdp",
        "payrolls",
        "industrial_production",
        "personal_consumption",
        "inflation",
    }


def test_discover_xlsx_url_prefers_qvqd():
    html = """
    <li><a href="/-/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/xlsx/ROUTPUTQvQd.xlsx?sc_lang=en&amp;hash=ABC">Vintages</a></li>
    <li><a href="/-/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/xlsx/routputMvQd.xlsx?sc_lang=en&amp;hash=DEF">Monthly</a></li>
    <li><a href="/-/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/xlsx/routput_first_second_third.xlsx?sc_lang=en&amp;hash=GHI">First</a></li>
    """
    resp = MagicMock()
    resp.raise_for_status = MagicMock()
    resp.text = html
    with patch("bitemporal.rtdsm.requests.get", return_value=resp):
        url = discover_xlsx_url("routput", prefer="QvQd")
    assert "ROUTPUTQvQd.xlsx" in url
    assert "first_second_third" not in url


def test_read_and_write_roundtrip(tmp_path, monkeypatch):
    import bitemporal.rtdsm as mod

    monkeypatch.setattr(mod, "RTDSM_DIR", tmp_path)
    xlsx = tmp_path / "toy.xlsx"
    wide = pd.DataFrame(
        {
            "DATE": ["1947:Q1", "1947:Q2"],
            "TOY65Q4": [100.0, 101.0],
            "TOY66Q1": [100.0, 102.0],
        }
    )
    wide.to_excel(xlsx, index=False, engine="openpyxl")
    panel = read_rtdsm_xlsx(xlsx, series_id="TOY")
    assert len(panel) == 4
    path = write_panel(panel, "toy", prefer_parquet=False)
    assert path.suffix == ".csv"
    loaded = pd.read_csv(path)
    assert len(loaded) == 4
