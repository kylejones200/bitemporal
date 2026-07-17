"""
fetch_vintages.py
=================
Pull *real* data straight from the source of record: FRED / ALFRED at the
St. Louis Fed.

**Default (no API key)** — ``pandas_datareader.data as web``::

    import pandas_datareader.data as web
    web.DataReader("UNRATE", "fred", start, end)

That is :func:`fetch_fred` / :func:`fetch_current`. It returns the *latest*
vintage only. For revision history without a key, use Philly Fed RTDSM
(``bitemporal fetch --rtdsm``). For ALFRED's complete vintage list, set
``FRED_API_KEY`` and use :func:`fetch_vintage_panel` / ``--alfred``.

Keyed ALFRED path (optional):
  enumerate every vintage via ``fred/series/vintagedates``, then batch
  ``series/observations`` with ``vintage_dates`` + ``output_type=2``.

Keyless multi-snapshot fallback:
  hit the same public ``fredgraph.csv`` endpoint as pandas_datareader, but
  add ``&vintage_date=`` once per requested knowledge date.

All bitemporal paths return a tidy DataFrame [period, vintage_date, value]
that drops into ``BitemporalSeries``.
"""

from __future__ import annotations

import io
import os
from collections.abc import Iterable, Sequence
from pathlib import Path

import pandas as pd
import requests

from bitemporal._paths import DATA_DIR

FRED_API = "https://api.stlouisfed.org/fred"
FRED_OBSERVATIONS = f"{FRED_API}/series/observations"
FRED_VINTAGEDATES = f"{FRED_API}/series/vintagedates"
FREDGRAPH = "https://fred.stlouisfed.org/graph/fredgraph.csv"

ALFRED_DIR = DATA_DIR / "alfred"

# Revision-prone series where as-known vs latest can flip a decision rule.
REVISION_SERIES: tuple[str, ...] = (
    "UNRATE",
    "PAYEMS",
    "GDPC1",
    "INDPRO",
    "RSAFS",
    "HOUST",
    "PCEPILFE",
    "JTSJOL",
    "DSPIC96",
)


# --------------------------------------------------------------------- #
# 0) pandas_datareader: default FRED pull — no API key
# --------------------------------------------------------------------- #
def fetch_fred(
    series_id: str | Sequence[str],
    start: str = "1948-01-01",
    end: str | None = None,
) -> pd.DataFrame:
    """Pull FRED series via ``pandas_datareader.data as web`` — no API key.

    Uses the public FRED CSV graph endpoint under the hood::

        import pandas_datareader.data as web
        web.DataReader("UNRATE", "fred", start, end)

    Returns the *current* vintage only (what FRED shows today). For revision
    history use Philly Fed RTDSM (``bitemporal fetch --rtdsm``) or the optional
    keyed ALFRED path (``--alfred``).
    """
    import pandas_datareader.data as web

    frame = web.DataReader(series_id, "fred", start, end)
    if isinstance(series_id, str):
        frame = frame[[series_id]]
    return frame


def fetch_current(
    series_id: str,
    start: str = "1948-01-01",
    end: str | None = None,
) -> pd.DataFrame:
    """Latest vintage of `series_id` as tidy ``[period, vintage_date, value]``.

    Wrapper around :func:`fetch_fred`. ``vintage_date`` is stamped as *today*
    because pandas_datareader can only hand you the current revision.
    """
    s = fetch_fred(series_id, start=start, end=end)[series_id].dropna()
    return pd.DataFrame(
        {
            "period": pd.to_datetime(s.index),
            "vintage_date": pd.Timestamp.today().normalize(),
            "value": pd.to_numeric(s.values, errors="coerce"),
        }
    ).reset_index(drop=True)


# --------------------------------------------------------------------- #
# A) keyed API: enumerate vintage dates, then batch-fetch snapshots
# --------------------------------------------------------------------- #
def get_vintage_dates(
    series_id: str,
    api_key: str,
    *,
    start: str = "1990-01-01",
    end: str = "9999-12-31",
    limit: int = 10_000,
    timeout: int = 60,
) -> list[str]:
    """Every ALFRED date when `series_id` gained or changed values."""
    response = requests.get(
        FRED_VINTAGEDATES,
        params={
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
            "realtime_start": start,
            "realtime_end": end,
            "limit": limit,
        },
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    dates = payload.get("vintage_dates")
    if not dates:
        raise ValueError(
            f"no vintage dates returned for {series_id} "
            f"(realtime_start={start}, realtime_end={end})"
        )
    return list(dates)


def batched(values: Sequence[str], size: int) -> Iterable[list[str]]:
    """Yield consecutive batches; size must stay within FRED vintage limits."""
    if size < 1:
        raise ValueError("batch size must be >= 1")
    for index in range(0, len(values), size):
        yield list(values[index : index + size])


def _tidy_observations(observations: list[dict]) -> pd.DataFrame:
    if not observations:
        return pd.DataFrame(columns=["period", "vintage_date", "value"])

    frame = pd.DataFrame(observations)
    # output_type=2 returns realtime_start as the vintage; some shapes use
    # an explicit vintage_date column — accept either.
    vintage_col = (
        "realtime_start" if "realtime_start" in frame.columns else "vintage_date"
    )
    panel = pd.DataFrame(
        {
            "period": pd.to_datetime(frame["date"]),
            "vintage_date": pd.to_datetime(frame[vintage_col]),
            "value": pd.to_numeric(frame["value"], errors="coerce"),
        }
    )
    return (
        panel.dropna(subset=["value"])
        .drop_duplicates(["period", "vintage_date"], keep="last")
        .sort_values(["period", "vintage_date"])
        .reset_index(drop=True)
    )


def fetch_vintage_panel(
    series_id: str,
    api_key: str,
    *,
    observation_start: str = "1948-01-01",
    vintage_start: str = "1990-01-01",
    vintage_end: str = "9999-12-31",
    batch_size: int = 100,
    output_type: int = 2,
    timeout: int = 60,
) -> pd.DataFrame:
    """Full ALFRED panel: every enumerated vintage × observation period.

    Uses ``series/vintagedates`` then batched ``series/observations`` with
    ``vintage_dates`` and ``output_type=2`` (all observations as known on each
    vintage). Batch size is configurable because FRED's per-request vintage
    limit varies by series and format (often 100–2000 for JSON).

    ``output_type=4`` is initial-release only — useful for first-print studies,
    not for as-of reconstruction of the full knowledge state.
    """
    vintage_dates = get_vintage_dates(
        series_id,
        api_key,
        start=vintage_start,
        end=vintage_end,
        timeout=timeout,
    )

    frames: list[pd.DataFrame] = []
    for batch in batched(vintage_dates, batch_size):
        response = requests.get(
            FRED_OBSERVATIONS,
            params={
                "series_id": series_id,
                "api_key": api_key,
                "file_type": "json",
                "observation_start": observation_start,
                "vintage_dates": ",".join(batch),
                "output_type": output_type,
            },
            timeout=timeout,
        )
        response.raise_for_status()
        frames.append(_tidy_observations(response.json().get("observations", [])))

    if not frames:
        return pd.DataFrame(columns=["period", "vintage_date", "value"])

    return (
        pd.concat(frames, ignore_index=True)
        .drop_duplicates(["period", "vintage_date"], keep="last")
        .sort_values(["period", "vintage_date"])
        .reset_index(drop=True)
    )


# Back-compat alias used in earlier drafts / docs.
get_vintage_panel = fetch_vintage_panel


def fetch_vintages_api(
    series_id: str,
    api_key: str,
    observation_start: str = "1948-01-01",
    realtime_start: str = "1900-01-01",
    realtime_end: str = "9999-12-31",
    timeout: int = 60,
) -> pd.DataFrame:
    """Compact revision history via a realtime-window observations request.

    Prefer ``fetch_vintage_panel`` when you want an explicit knowledge-state
    snapshot for every ALFRED vintage date. This path remains useful as a
    denser SCD2-style alternative (one row per revision interval).
    """
    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "observation_start": observation_start,
        "realtime_start": realtime_start,
        "realtime_end": realtime_end,
    }
    resp = requests.get(FRED_OBSERVATIONS, params=params, timeout=timeout)
    resp.raise_for_status()
    return _tidy_observations(resp.json().get("observations", []))


def alfred_panel_path(series_id: str, *, ext: str = "parquet") -> Path:
    return ALFRED_DIR / f"{series_id.lower()}_full_vintages.{ext}"


def write_alfred_panel(
    panel: pd.DataFrame,
    series_id: str,
    *,
    prefer_parquet: bool = True,
) -> Path:
    """Write tidy panel under data/alfred/; parquet when pyarrow is available."""
    ALFRED_DIR.mkdir(parents=True, exist_ok=True)
    out = panel.copy()
    if "value" in out.columns and series_id.upper() == "UNRATE" and "unrate" not in out.columns:
        # Keep UNRATE cache readable by older loaders that expect `unrate`.
        out = out.rename(columns={"value": "unrate"})
        value_col = "unrate"
    else:
        value_col = "value" if "value" in out.columns else "unrate"

    keep = [c for c in ("period", "vintage_date", value_col) if c in out.columns]
    out = out[keep]

    if prefer_parquet:
        path = alfred_panel_path(series_id, ext="parquet")
        try:
            out.to_parquet(path, index=False)
            return path
        except (ImportError, ValueError):
            pass

    path = alfred_panel_path(series_id, ext="csv")
    out.to_csv(path, index=False)
    return path


def fetch_alfred_corpus(
    series_ids: Sequence[str] | None = None,
    *,
    api_key: str | None = None,
    observation_start: str = "1948-01-01",
    vintage_start: str = "1990-01-01",
    batch_size: int = 100,
    write: bool = True,
) -> dict[str, pd.DataFrame]:
    """Fetch a revision-prone ALFRED corpus (default: REVISION_SERIES)."""
    key = api_key or os.environ.get("FRED_API_KEY")
    if not key:
        raise EnvironmentError(
            "FRED_API_KEY is required for ALFRED corpus fetch "
            "(https://fred.stlouisfed.org/docs/api/api_key.html)"
        )

    ids = list(series_ids) if series_ids is not None else list(REVISION_SERIES)
    result: dict[str, pd.DataFrame] = {}
    for series_id in ids:
        panel = fetch_vintage_panel(
            series_id,
            key,
            observation_start=observation_start,
            vintage_start=vintage_start,
            batch_size=batch_size,
        )
        result[series_id] = panel
        if write:
            path = write_alfred_panel(panel, series_id)
            print(
                f"{series_id}: {len(panel):,} facts, "
                f"{panel['vintage_date'].nunique()} vintages -> {path}"
            )
    return result


# --------------------------------------------------------------------- #
# B) keyless: one snapshot per requested vintage date
# --------------------------------------------------------------------- #
def fetch_snapshot_keyless(
    series_id: str,
    vintage_date: str,
    observation_start: str = "1948-01-01",
    observation_end: str = "2100-01-01",
    timeout: int = 30,
) -> pd.DataFrame:
    """Series `series_id` exactly as it stood on `vintage_date`, no key needed."""
    params = {
        "id": series_id,
        "cosd": observation_start,
        "coed": observation_end,
        "vintage_date": vintage_date,
    }
    resp = requests.get(FREDGRAPH, params=params, timeout=timeout)
    resp.raise_for_status()
    raw = pd.read_csv(io.StringIO(resp.text))
    raw.columns = ["period", "value"]
    raw["value"] = pd.to_numeric(raw["value"], errors="coerce")
    raw = raw.dropna(subset=["value"])
    raw["period"] = pd.to_datetime(raw["period"])
    raw["vintage_date"] = pd.to_datetime(vintage_date)
    return raw[["period", "vintage_date", "value"]].reset_index(drop=True)


def fetch_vintages_keyless(
    series_id: str, vintage_dates: list[str]
) -> pd.DataFrame:
    """Stack several keyless snapshots into one bitemporal panel."""
    frames = [fetch_snapshot_keyless(series_id, vd) for vd in vintage_dates]
    return (
        pd.concat(frames, ignore_index=True)
        .sort_values(["period", "vintage_date"])
        .reset_index(drop=True)
    )


# --------------------------------------------------------------------- #
if __name__ == "__main__":
    # Default path: pandas_datareader — no API key.
    try:
        import pandas_datareader.data as web

        raw = web.DataReader("UNRATE", "fred", "1948-01-01")
        print(
            f"web.DataReader('UNRATE', 'fred', …) -> "
            f"{len(raw):,} months, last = {raw.index.max():%Y-%m} "
            f"@ {raw['UNRATE'].iloc[-1]}"
        )
    except Exception as e:
        print(f"(skipped web.DataReader: {type(e).__name__}: {e})")

    from bitemporal.panel import refresh_with_pandas_datareader

    print("Refreshing UNRATE panel via pandas_datareader (no API key) …")
    try:
        panel = refresh_with_pandas_datareader()
        print(
            f"wrote {panel.n_facts:,} facts across {panel.n_vintages} vintages "
            f"-> {panel.path}"
        )
        print(
            "April 2020 as known 2020-06-01:",
            panel.series.as_of("2020-04-01", "2020-06-01"),
            "→ latest:",
            panel.series.latest("2020-04-01"),
        )
    except Exception as e:
        print(f"(refresh failed: {type(e).__name__}: {e})")
        print("Falling back to a three-vintage keyless demo stack.")
        df = fetch_vintages_keyless(
            "UNRATE",
            ["2018-02-02", "2020-05-08", "2025-07-03"],
        )
        print(df.groupby("vintage_date")["period"].agg(["count", "max"]))

    # Optional: full ALFRED history when explicitly keyed.
    key = os.environ.get("FRED_API_KEY")
    if key:
        print("FRED_API_KEY set — also fetching full ALFRED revision history …")
        df = fetch_vintage_panel("UNRATE", api_key=key)
        out = write_alfred_panel(df, "UNRATE")
        print(
            f"wrote {len(df):,} ALFRED facts across "
            f"{df['vintage_date'].nunique()} vintages -> {out}"
        )

