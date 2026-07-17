"""
rtdsm.py
========
Philadelphia Fed Real-Time Data Set for Macroeconomists (RTDSM).

Each Excel workbook is a vintage matrix: rows are observation periods, columns
are knowledge-state vintages. This module discovers the current download URL
from the variable page, downloads the workbook, and melts it into the same tidy
``(period, vintage_date, value)`` shape used by ``BitemporalSeries``.

Docs / index:
  https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/real-time-data-set-for-macroeconomists

Vintage dating convention (Philly Fed):
  - Quarterly vintages (…yyQq): data as known mid-quarter
    (February / May / August / November) — we stamp the 15th of that month.
  - Monthly vintages (…yyMm): data as known in that month — we stamp the 15th.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin

import pandas as pd
import requests

from bitemporal._paths import DATA_DIR
from bitemporal.series import BitemporalSeries

PHILLY_BASE = "https://www.philadelphiafed.org"
VARIABLE_PAGE = (
    PHILLY_BASE + "/surveys-and-data/real-time-data-research/{slug}"
)
RTDSM_DIR = DATA_DIR / "rtdsm"
RAW_DIR = RTDSM_DIR / "raw"

# Mid-month of the vintage quarter (Philly Fed convention).
_QUARTER_MONTH = {1: 2, 2: 5, 3: 8, 4: 11}

_XLSX_HREF = re.compile(
    r'href="(/-?/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/xlsx/'
    r'[^"]+\.xlsx[^"]*)"',
    re.IGNORECASE,
)
_VINTAGE_COL = re.compile(
    r"^(?P<root>[A-Za-z]+)(?P<yy>\d{2})(?:Q(?P<q>[1-4])|M(?P<m>\d{1,2}))$",
    re.IGNORECASE,
)
_PERIOD_Q = re.compile(r"^(?P<y>\d{4}):Q(?P<q>[1-4])$", re.IGNORECASE)
_PERIOD_M = re.compile(r"^(?P<y>\d{4}):(?P<m>\d{2})$")


@dataclass(frozen=True)
class RtdsmSeries:
    """One RTDSM variable in the benchmark corpus."""

    key: str  # local parquet stem, e.g. real_gdp
    slug: str  # Philly Fed URL slug, e.g. routput
    mnemonic: str  # e.g. ROUTPUT
    prefer: str  # substring preferred in the xlsx filename (QvQd / MvMd / …)
    description: str


# Benchmark corpus aligned with the article roadmap.
BENCHMARK: tuple[RtdsmSeries, ...] = (
    RtdsmSeries(
        "real_gdp",
        "routput",
        "ROUTPUT",
        "QvQd",
        "Real GNP/GDP",
    ),
    RtdsmSeries(
        "nominal_gdp",
        "noutput",
        "NOUTPUT",
        "QvQd",
        "Nominal GNP/GDP",
    ),
    RtdsmSeries(
        "payrolls",
        "employ",
        "EMPLOY",
        "MvMd",
        "Nonfarm payroll employment",
    ),
    RtdsmSeries(
        "industrial_production",
        "ipt",
        "IPT",
        "MvMd",
        "Industrial production index (total)",
    ),
    RtdsmSeries(
        "personal_consumption",
        "rcon",
        "RCON",
        "QvQd",
        "Real personal consumption expenditures",
    ),
    RtdsmSeries(
        "inflation",
        "pcpi",
        "PCPI",
        "MvMd",
        "Consumer price index (monthly vintages)",
    ),
)


def parse_observation_period(label: object) -> pd.Timestamp | pd.NaT:
    """Parse Philly Fed period labels like ``1947:Q1`` or ``1939:01``."""
    if label is None or (isinstance(label, float) and pd.isna(label)):
        return pd.NaT
    text = str(label).strip()
    mq = _PERIOD_Q.match(text)
    if mq:
        year = int(mq.group("y"))
        quarter = int(mq.group("q"))
        month = (quarter - 1) * 3 + 1
        return pd.Timestamp(year=year, month=month, day=1)
    mm = _PERIOD_M.match(text)
    if mm:
        return pd.Timestamp(year=int(mm.group("y")), month=int(mm.group("m")), day=1)
    # Already a datetime from Excel.
    try:
        return pd.Timestamp(label)
    except (ValueError, TypeError):
        return pd.NaT


def parse_vintage_header(header: object) -> pd.Timestamp | pd.NaT:
    """Map ``ROUTPUT65Q4`` / ``EMPLOY64M12`` column headers to vintage dates."""
    if header is None or (isinstance(header, float) and pd.isna(header)):
        return pd.NaT
    text = str(header).strip()
    if text.upper() == "DATE":
        return pd.NaT
    match = _VINTAGE_COL.match(text)
    if not match:
        return pd.NaT
    yy = int(match.group("yy"))
    year = 1900 + yy if yy >= 50 else 2000 + yy
    # Philly Fed started in the 1960s; yy=00..49 → 2000..2049 is correct for
    # modern vintages. Pre-1950 two-digit years do not appear in column headers.
    if match.group("q"):
        month = _QUARTER_MONTH[int(match.group("q"))]
        return pd.Timestamp(year=year, month=month, day=15)
    month = int(match.group("m"))
    if not 1 <= month <= 12:
        return pd.NaT
    return pd.Timestamp(year=year, month=month, day=15)


def discover_xlsx_url(slug: str, *, prefer: str = "QvQd", timeout: int = 60) -> str:
    """Scrape the variable page for the preferred complete-vintage workbook URL."""
    page_url = VARIABLE_PAGE.format(slug=slug.lower())
    resp = requests.get(page_url, timeout=timeout)
    resp.raise_for_status()
    hrefs = [html.unescape(h) for h in _XLSX_HREF.findall(resp.text)]
    # Skip first/second/third release files — those are growth-rate specials.
    history = [
        h
        for h in hrefs
        if "first_second_third" not in h.lower() and "first-second-third" not in h.lower()
    ]
    if not history:
        raise FileNotFoundError(f"no complete-vintage xlsx links on {page_url}")

    prefer_l = prefer.lower()
    preferred = [h for h in history if prefer_l in Path(h.split("?")[0]).name.lower()]
    chosen = preferred[0] if preferred else history[0]
    return urljoin(PHILLY_BASE, chosen)


def download_xlsx(
    slug: str,
    *,
    prefer: str = "QvQd",
    dest: Path | None = None,
    timeout: int = 120,
) -> Path:
    """Download the preferred workbook for ``slug`` into ``data/rtdsm/raw/``."""
    url = discover_xlsx_url(slug, prefer=prefer, timeout=timeout)
    filename = Path(url.split("?")[0]).name
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = dest or (RAW_DIR / filename)
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    if "html" in (resp.headers.get("content-type") or "").lower():
        raise RuntimeError(f"expected xlsx for {slug}, got HTML from {url}")
    path.write_bytes(resp.content)
    return path


def wide_to_tidy(df: pd.DataFrame, *, series_id: str | None = None) -> pd.DataFrame:
    """Melt a Philly Fed vintage matrix into tidy period/vintage_date/value rows."""
    work = df.copy()
    # Header may already be row 0 or the first column named DATE.
    if str(work.iloc[0, 0]).strip().upper() == "DATE":
        work.columns = [str(c).strip() for c in work.iloc[0].tolist()]
        work = work.iloc[1:].reset_index(drop=True)

    date_col = work.columns[0]
    long = work.melt(id_vars=[date_col], var_name="vintage_raw", value_name="value")
    long["period"] = long[date_col].map(parse_observation_period)
    long["vintage_date"] = long["vintage_raw"].map(parse_vintage_header)
    long["value"] = pd.to_numeric(long["value"], errors="coerce")
    out = (
        long.dropna(subset=["period", "vintage_date", "value"])
        .loc[:, ["period", "vintage_date", "value"]]
        .drop_duplicates(["period", "vintage_date"], keep="last")
        .sort_values(["period", "vintage_date"])
        .reset_index(drop=True)
    )
    if series_id:
        out.insert(0, "series_id", series_id)
    return out


def read_rtdsm_xlsx(
    path: Path | str,
    *,
    series_id: str | None = None,
    sheet_name: int | str = 0,
) -> pd.DataFrame:
    """Read a downloaded RTDSM workbook into a tidy panel."""
    raw = pd.read_excel(path, sheet_name=sheet_name, header=None, engine="openpyxl")
    return wide_to_tidy(raw, series_id=series_id)


def panel_path(key: str, *, ext: str = "parquet") -> Path:
    return RTDSM_DIR / f"{key}.{ext}"


def write_panel(panel: pd.DataFrame, key: str, *, prefer_parquet: bool = True) -> Path:
    RTDSM_DIR.mkdir(parents=True, exist_ok=True)
    if prefer_parquet:
        path = panel_path(key, ext="parquet")
        try:
            panel.to_parquet(path, index=False)
            return path
        except (ImportError, ValueError):
            pass
    path = panel_path(key, ext="csv")
    panel.to_csv(path, index=False)
    return path


def load_rtdsm_panel(key: str) -> BitemporalSeries:
    """Load a cached benchmark panel as a ``BitemporalSeries``."""
    for ext in ("parquet", "csv"):
        path = panel_path(key, ext=ext)
        if path.exists():
            df = pd.read_parquet(path) if ext == "parquet" else pd.read_csv(path)
            tidy = df[["period", "vintage_date", "value"]].copy()
            tidy["period"] = pd.to_datetime(tidy["period"])
            tidy["vintage_date"] = pd.to_datetime(tidy["vintage_date"])
            tidy["value"] = pd.to_numeric(tidy["value"], errors="coerce")
            return BitemporalSeries(tidy.dropna(subset=["value"]))
    raise FileNotFoundError(
        f"no RTDSM panel for {key!r}; run `bitemporal fetch --rtdsm` first"
    )


def fetch_series(
    spec: RtdsmSeries | str,
    *,
    write: bool = True,
    keep_raw: bool = True,
) -> pd.DataFrame:
    """Download + tidy one RTDSM variable (by benchmark key or RtdsmSeries)."""
    if isinstance(spec, str):
        matches = [s for s in BENCHMARK if s.key == spec or s.slug == spec.lower()]
        if not matches:
            # Treat as a free-form Philly slug with best-effort prefer.
            spec = RtdsmSeries(spec.lower(), spec.lower(), spec.upper(), "MvMd", spec)
        else:
            spec = matches[0]

    raw_path = download_xlsx(spec.slug, prefer=spec.prefer)
    panel = read_rtdsm_xlsx(raw_path, series_id=spec.mnemonic)
    if not keep_raw:
        raw_path.unlink(missing_ok=True)
    if write:
        path = write_panel(panel, spec.key)
        print(
            f"{spec.key} ({spec.mnemonic}): {len(panel):,} facts, "
            f"{panel['vintage_date'].nunique()} vintages -> {path}"
        )
    return panel


def fetch_benchmark(
    keys: Optional[list[str]] = None,
    *,
    write: bool = True,
    keep_raw: bool = True,
) -> dict[str, pd.DataFrame]:
    """Fetch the RTDSM benchmark corpus (or a subset of keys)."""
    specs = list(BENCHMARK)
    if keys:
        wanted = {k.lower() for k in keys}
        specs = [s for s in BENCHMARK if s.key in wanted or s.slug in wanted]
        missing = wanted - {s.key for s in specs} - {s.slug for s in specs}
        if missing:
            raise KeyError(f"unknown RTDSM keys: {sorted(missing)}")

    return {
        spec.key: fetch_series(spec, write=write, keep_raw=keep_raw) for spec in specs
    }


def corpus_summary(keys: Optional[list[str]] = None) -> pd.DataFrame:
    """Row counts / vintage spans for cached benchmark panels."""
    rows = []
    specs = (
        [s for s in BENCHMARK if s.key in set(keys or [])]
        if keys
        else list(BENCHMARK)
    )
    for spec in specs:
        try:
            series = load_rtdsm_panel(spec.key)
        except FileNotFoundError:
            rows.append(
                {
                    "key": spec.key,
                    "mnemonic": spec.mnemonic,
                    "n_facts": 0,
                    "n_vintages": 0,
                    "n_periods": 0,
                    "status": "missing",
                }
            )
            continue
        frame = series.frame
        rows.append(
            {
                "key": spec.key,
                "mnemonic": spec.mnemonic,
                "n_facts": len(frame),
                "n_vintages": frame["vintage_date"].nunique(),
                "n_periods": frame["period"].nunique(),
                "first_vintage": str(frame["vintage_date"].min().date()),
                "last_vintage": str(frame["vintage_date"].max().date()),
                "status": "ok",
            }
        )
    return pd.DataFrame(rows)


if __name__ == "__main__":
    print("Fetching Philly Fed RTDSM benchmark corpus …")
    fetch_benchmark()
    print(corpus_summary().to_string(index=False))
