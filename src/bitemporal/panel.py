"""
panel.py
========
Load the best available UNRATE bitemporal panel.

Priority:
  1. Cached densified panel at data/unrate_vintages_full.csv
     (demo revisions + live FRED via pandas_datareader — no API key)
  2. Cached ALFRED panel at data/alfred/… (optional; needs FRED_API_KEY to refresh)
  3. Live pandas_datareader refresh of the demo panel, then cache
  4. Bundled demonstration panel at data/unrate_vintages.csv (~5 vintages)

Default network path is always::

    import pandas_datareader.data as web
    web.DataReader("UNRATE", "fred", …)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import polars as pl

from bitemporal._paths import DATA_DIR
from bitemporal.fetch_vintages import (
    alfred_panel_path,
    fetch_current,
    fetch_vintage_panel,
    write_alfred_panel,
)
from bitemporal.series import BitemporalSeries

FULL_PANEL_NAME = "unrate_vintages_full.csv"
DEMO_PANEL_NAME = "unrate_vintages.csv"


@dataclass(frozen=True)
class PanelLoad:
    """Loaded series plus provenance for UI / CLI banners."""

    series: BitemporalSeries
    source: str  # "alfred" | "full_cache" | "pandas_datareader" | "demo" | "explicit"
    path: Path
    n_vintages: int
    n_periods: int
    n_facts: int


def full_panel_path() -> Path:
    return DATA_DIR / FULL_PANEL_NAME


def demo_panel_path() -> Path:
    return DATA_DIR / DEMO_PANEL_NAME


def alfred_unrate_path() -> Path | None:
    """Return the best on-disk ALFRED UNRATE cache, if any."""
    for ext in ("parquet", "csv"):
        path = alfred_panel_path("UNRATE", ext=ext)
        if path.exists():
            return path
    return None


def series_from_frame(df: pl.DataFrame) -> BitemporalSeries:
    """Build a BitemporalSeries from a tidy frame with flexible value column."""
    cols = {c.lower(): c for c in df.columns}
    period_col = cols.get("period")
    vintage_col = cols.get("vintage_date")
    if period_col is None or vintage_col is None:
        raise ValueError("frame needs period and vintage_date columns")

    value_col = None
    for name in ("unrate", "value", "production_boe", "proved_reserves_bn_boe"):
        if name in cols:
            value_col = cols[name]
            break
    if value_col is None:
        raise ValueError("frame needs a value column (unrate/value/...)")

    return BitemporalSeries.from_frame(
        df, period_col=period_col, vintage_col=vintage_col, value_col=value_col
    )


def series_from_csv(path: Path | str) -> BitemporalSeries:
    return series_from_frame(pl.read_csv(path, try_parse_dates=False))


def series_from_path(path: Path | str) -> BitemporalSeries:
    p = Path(path)
    if p.suffix.lower() == ".parquet":
        return series_from_frame(pl.read_parquet(p))
    return series_from_csv(p)


def _write_cache(df: pl.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    out = df
    cols_lower = {c.lower(): c for c in out.columns}
    if "value" in cols_lower and "unrate" not in cols_lower:
        out = out.rename({cols_lower["value"]: "unrate"})
    keep = [c for c in ("period", "vintage_date", "unrate") if c in out.columns]
    out.select(keep).write_csv(path)


def _meta(series: BitemporalSeries, source: str, path: Path) -> PanelLoad:
    return PanelLoad(
        series=series,
        source=source,
        path=path,
        n_vintages=series.n_vintages(),
        n_periods=series.n_periods(),
        n_facts=series.n_facts(),
    )


def refresh_with_alfred(
    *,
    api_key: str | None = None,
    observation_start: str = "1948-01-01",
    vintage_start: str = "1990-01-01",
    batch_size: int = 100,
    cache: bool = True,
) -> PanelLoad:
    """Replace the five-vintage demo with the full ALFRED UNRATE record."""
    key = api_key or os.environ.get("FRED_API_KEY")
    if not key:
        raise EnvironmentError(
            "FRED_API_KEY is required for ALFRED refresh "
            "(https://fred.stlouisfed.org/docs/api/api_key.html)"
        )

    panel = fetch_vintage_panel(
        "UNRATE",
        key,
        observation_start=observation_start,
        vintage_start=vintage_start,
        batch_size=batch_size,
    )
    # fetch_vintages still returns a pandas frame (pandas_datareader / ALFRED);
    # convert at the boundary — panel storage is Polars.
    panel_pl = pl.from_pandas(panel) if not isinstance(panel, pl.DataFrame) else panel
    path = write_alfred_panel(panel, "UNRATE") if cache else alfred_panel_path("UNRATE")
    if cache:
        _write_cache(panel_pl, full_panel_path())
    return _meta(series_from_frame(panel_pl), "alfred", path)


def refresh_with_pandas_datareader(cache: bool = True) -> PanelLoad:
    """Merge the live FRED vintage onto the bundled demo panel.

    Default FRED path — **no API key**::

        import pandas_datareader.data as web
        web.DataReader("UNRATE", "fred", …)

    Returns only the *current* revision. Historical vintages — and the real
    first-to-latest revisions — come from the bundled demo panel. The merge
    extends coverage to the latest month and stamps today's knowledge date on
    the current vintage.

    For a full revision corpus without a FRED key, use Philly Fed RTDSM
    (``bitemporal fetch --rtdsm``). For ALFRED's complete vintage list, use
    ``refresh_with_alfred`` (requires ``FRED_API_KEY``).
    """
    demo = pl.read_csv(demo_panel_path(), try_parse_dates=False)
    demo_tidy = (
        demo.select(
            pl.col("period").cast(pl.Utf8).str.to_date(strict=False).alias("period"),
            pl.col("vintage_date").cast(pl.Utf8).str.to_date(strict=False).alias("vintage_date"),
            pl.col("unrate").cast(pl.Float64, strict=False).alias("value"),
        )
        .drop_nulls(subset=["value"])
    )

    current_pd = fetch_current("UNRATE")
    current = pl.from_pandas(current_pd)
    # Normalize column names / dtypes.
    if "value" not in current.columns and "UNRATE" in current.columns:
        current = current.rename({"UNRATE": "value"})
    current = current.select(
        pl.col("period").cast(pl.Date),
        pl.col("vintage_date").cast(pl.Date),
        pl.col("value").cast(pl.Float64),
    )
    live_vd = current["vintage_date"][0]
    demo_tidy = demo_tidy.filter(pl.col("vintage_date") != live_vd)

    df = (
        pl.concat([demo_tidy, current], how="vertical_relaxed")
        .sort(["period", "vintage_date"])
        .unique(subset=["period", "vintage_date"], keep="last")
    )
    path = full_panel_path()
    if cache:
        _write_cache(df, path)
    return _meta(series_from_frame(df), "pandas_datareader", path)


# Back-compat aliases from earlier drafts.
densify_pandas_datareader = refresh_with_pandas_datareader
densify_keyless = refresh_with_pandas_datareader


def ensure_full_panel(
    *,
    force: bool = False,
    allow_network: bool = True,
) -> PanelLoad:
    """Ensure a refreshed panel exists on disk; return the loaded series.

    Network refresh always uses pandas_datareader (no API key). Falls back to
    the bundled demo panel if network is disabled or fetch fails. An on-disk
    ALFRED cache is used if present and densified cache is missing.
    """
    path = full_panel_path()
    if path.exists() and not force:
        return _meta(series_from_csv(path), "full_cache", path)

    alfred = alfred_unrate_path()
    if alfred is not None and not force:
        return _meta(series_from_path(alfred), "alfred", alfred)

    if not allow_network:
        demo = demo_panel_path()
        return _meta(series_from_csv(demo), "demo", demo)

    try:
        return refresh_with_pandas_datareader()
    except Exception:
        demo = demo_panel_path()
        return _meta(series_from_csv(demo), "demo", demo)


def load_unrate_panel(
    *,
    prefer_full: bool = True,
    path: Optional[Path | str] = None,
    ensure: bool = False,
) -> PanelLoad:
    """Load the best available UNRATE panel for analysis / demos.

    Parameters
    ----------
    prefer_full:
        If true, prefer densified / ALFRED caches when present.
    path:
        Explicit CSV/parquet override.
    ensure:
        If true and no full cache exists, refresh via pandas_datareader
        (no API key).
    """
    if path is not None:
        p = Path(path)
        return _meta(series_from_path(p), "explicit", p)

    if prefer_full:
        full = full_panel_path()
        if full.exists():
            return _meta(series_from_csv(full), "full_cache", full)

        alfred = alfred_unrate_path()
        if alfred is not None:
            return _meta(series_from_path(alfred), "alfred", alfred)

    if ensure:
        return ensure_full_panel(allow_network=True)

    demo = demo_panel_path()
    return _meta(series_from_csv(demo), "demo", demo)
