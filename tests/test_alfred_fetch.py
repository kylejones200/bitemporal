"""Tests for ALFRED vintage enumeration and panel loading priority."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from bitemporal.fetch_vintages import (
    REVISION_SERIES,
    batched,
    fetch_vintage_panel,
    get_vintage_dates,
    write_alfred_panel,
)
from bitemporal.panel import load_unrate_panel, series_from_frame


def test_batched_chunks():
    assert list(batched(["a", "b", "c", "d", "e"], 2)) == [
        ["a", "b"],
        ["c", "d"],
        ["e"],
    ]


def test_batched_rejects_empty_size():
    with pytest.raises(ValueError):
        list(batched(["a"], 0))


def test_revision_series_includes_unrate_and_payems():
    assert "UNRATE" in REVISION_SERIES
    assert "PAYEMS" in REVISION_SERIES
    assert "GDPC1" in REVISION_SERIES


def test_get_vintage_dates_parses_json():
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {
        "vintage_dates": ["2020-05-08", "2020-06-05", "2025-07-03"]
    }
    with patch("bitemporal.fetch_vintages.requests.get", return_value=mock_resp) as get:
        dates = get_vintage_dates("UNRATE", api_key="x", start="2020-01-01")
    assert dates == ["2020-05-08", "2020-06-05", "2025-07-03"]
    params = get.call_args.kwargs["params"]
    assert params["series_id"] == "UNRATE"
    assert params["realtime_start"] == "2020-01-01"


def test_fetch_vintage_panel_batches_and_tidies(tmp_path):
    dates_resp = MagicMock()
    dates_resp.raise_for_status = MagicMock()
    dates_resp.json.return_value = {
        "vintage_dates": [f"2020-0{i}-01" for i in range(1, 6)]
    }

    def obs_payload(batch_dates: list[str]) -> dict:
        rows = []
        for vd in batch_dates:
            rows.append(
                {
                    "date": "2020-04-01",
                    "realtime_start": vd,
                    "realtime_end": "9999-12-31",
                    "value": "14.7" if vd < "2020-04-01" else "14.8",
                }
            )
        return {"observations": rows}

    call_count = {"n": 0}

    def fake_get(url, params=None, timeout=60):
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        if "vintagedates" in url:
            resp.json.return_value = dates_resp.json.return_value
            return resp
        call_count["n"] += 1
        batch = params["vintage_dates"].split(",")
        resp.json.return_value = obs_payload(batch)
        return resp

    with patch("bitemporal.fetch_vintages.requests.get", side_effect=fake_get):
        panel = fetch_vintage_panel(
            "UNRATE",
            api_key="x",
            vintage_start="2020-01-01",
            batch_size=2,
            output_type=2,
        )

    assert call_count["n"] == 3  # 5 dates / batch_size 2
    assert set(panel.columns) == {"period", "vintage_date", "value"}
    assert panel["vintage_date"].nunique() == 5
    assert len(panel) == 5


def test_write_alfred_panel_csv_fallback(tmp_path, monkeypatch):
    import bitemporal.fetch_vintages as fv

    monkeypatch.setattr(fv, "ALFRED_DIR", tmp_path)
    panel = pd.DataFrame(
        {
            "period": pd.to_datetime(["2020-04-01", "2020-04-01"]),
            "vintage_date": pd.to_datetime(["2020-05-08", "2025-07-03"]),
            "value": [14.7, 14.8],
        }
    )
    # Force CSV by making parquet fail.
    with patch.object(pd.DataFrame, "to_parquet", side_effect=ImportError("no pyarrow")):
        path = write_alfred_panel(panel, "UNRATE", prefer_parquet=True)
    assert path.suffix == ".csv"
    assert path.exists()
    import polars as pl

    loaded = series_from_frame(pl.read_csv(path, try_parse_dates=False))
    assert loaded.as_of("2020-04-01", "2020-06-01") == 14.7


def test_load_prefers_densified_over_alfred(tmp_path, monkeypatch):
    import bitemporal.panel as panel_mod

    monkeypatch.setattr(panel_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(
        panel_mod,
        "alfred_panel_path",
        lambda series_id, *, ext="parquet": tmp_path
        / "alfred"
        / f"{series_id.lower()}_full_vintages.{ext}",
    )
    alfred_dir = tmp_path / "alfred"
    alfred_dir.mkdir()
    df = pd.DataFrame(
        {
            "period": ["2020-04-01", "2020-04-01"],
            "vintage_date": ["2020-05-08", "2025-07-03"],
            "unrate": [14.7, 14.8],
        }
    )
    csv_path = alfred_dir / "unrate_full_vintages.csv"
    df.to_csv(csv_path, index=False)

    densified = tmp_path / "unrate_vintages_full.csv"
    densified.write_text(
        "period,vintage_date,unrate\n"
        "2020-04-01,2020-05-08,14.7\n"
        "2020-04-01,2025-07-03,14.8\n"
        "2020-04-01,2026-07-16,14.8\n"
    )

    with patch.object(panel_mod, "full_panel_path", return_value=densified):
        with patch.object(
            panel_mod,
            "demo_panel_path",
            return_value=tmp_path / "missing_demo.csv",
        ):
            loaded = load_unrate_panel(prefer_full=True)

    assert loaded.source == "full_cache"
    assert loaded.n_vintages == 3
    assert loaded.path == densified
