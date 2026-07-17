"""
revision_taxonomy.py
====================
Not every revision is the same kind of news.

BLS unemployment revisions cluster by lag. The Seasonal Factors Revision,
published each January, re-estimates seasonal adjustment weights using five
additional years of history and revises roughly the previous 60 months of the
adjusted series. Population control updates, typically coinciding with decennial
census benchmarks and extraordinary demographic events, revise further back.
Late-arriving respondent data changes only the most recent one to three months
before the picture stabilises.

Lag is evidence, not proof of cause. A short-lag revision is consistent with
late-arriving data; a medium-lag revision is consistent with seasonal
re-estimation; a long-lag revision is consistent with benchmark or methodology
changes. If your as-of join carries a revision_lag_class column alongside the
value, a downstream model can triage revisions without pretending the lag alone
establishes mechanism.

Functions:
    classify_revision(series, vintage_a, vintage_b)  -- revisions + lag classes
    revision_signature(series)                       -- sparse panels, vintage pairs
    revision_events(series)                          -- dense panels, event-level
"""

from __future__ import annotations

import pandas as pd

from bitemporal._paths import DATA_DIR, FIGURES_DIR
from bitemporal.series import BitemporalSeries


def _lag_months(period: pd.Timestamp, knowledge_date: pd.Timestamp) -> int:
    """Calendar months between the valid-time period and the knowledge date."""
    return (
        (knowledge_date.year - period.year) * 12
        + (knowledge_date.month - period.month)
    )


def _classify(lag: int) -> str:
    """Heuristic lag class from the distance between period and knowledge date.

    These classes are intentionally descriptive, not causal. BLS seasonal
    re-estimation often touches periods up to ~60 months old, anything older is
    in the benchmark/methodology window, and lags under four months are in the
    late-data window.
    """
    if lag <= 3:
        return "short_lag"
    if lag <= 60:
        return "medium_lag"
    return "long_lag"


def classify_revision(
    series: BitemporalSeries,
    vintage_a: str,
    vintage_b: str,
) -> pd.DataFrame:
    """Periods that revised between vintage_a and vintage_b, with lag classes.

    Compares the series as known at vintage_a against the series as known at
    vintage_b and returns every period whose published value changed, annotated:

        period         -- the valid-time period that changed
        delta          -- new value minus old value (positive = revised up)
        lag_months     -- months between period and vintage_b (the knowledge date)
        revision_lag_class  -- 'short_lag', 'medium_lag', or 'long_lag'

    The revision_lag_class is the column a production system should carry
    alongside any revised value. It supports triage without claiming the lag
    alone proves the revision mechanism.
    """
    vintage_b_ts = pd.to_datetime(vintage_b)
    snap_a = series.snapshot(vintage_a)
    snap_b = series.snapshot(vintage_b)
    common = snap_a.index.intersection(snap_b.index)
    delta = (snap_b.loc[common] - snap_a.loc[common]).round(4)
    revised = delta[delta != 0].rename("delta").reset_index()
    revised.columns = ["period", "delta"]
    revised["lag_months"] = revised["period"].apply(
        lambda p: _lag_months(p, vintage_b_ts)
    )
    revised["revision_lag_class"] = revised["lag_months"].apply(_classify)
    return revised.sort_values("period").reset_index(drop=True)


def revision_signature(series: BitemporalSeries) -> pd.DataFrame:
    """All revision events across the full vintage panel, with lag classes.

    Iterates over consecutive vintage pairs and stacks the classify_revision
    output. The result is the dataset a revision-aware feature store would
    maintain: for every advance of the knowledge clock, here is what moved,
    by how much, and how old the affected period was.

    The vintage_pair column shows which knowledge-clock step each revision
    belongs to, so you can slice by period of time rather than by affected
    observation.
    """
    vintages = series.vintages()
    if len(vintages) < 2:
        return pd.DataFrame(
            columns=[
                "period",
                "delta",
                "lag_months",
                "revision_lag_class",
                "vintage_pair",
            ]
        )
    chunks = []
    for va, vb in zip(vintages[:-1], vintages[1:]):
        chunk = classify_revision(series, str(va.date()), str(vb.date()))
        chunk["vintage_pair"] = f"{va.date()} → {vb.date()}"
        chunks.append(chunk)
    return pd.concat(chunks, ignore_index=True)


def revision_events(series: BitemporalSeries) -> pd.DataFrame:
    """Every value change in knowledge order — efficient for dense vintage panels.

  For panels with hundreds of vintages (e.g. Philadelphia Fed RTDSM), this
  walks the long table directly instead of diffing every consecutive snapshot.
    """
    df = series.frame.sort_values(["period", "vintage_date"]).copy()
    prev = df.groupby("period", sort=False)["value"].shift()
    changed = df[prev.notna() & (df["value"].round(10) != prev.round(10))].copy()
    if changed.empty:
        return pd.DataFrame(
            columns=[
                "period",
                "delta",
                "lag_months",
                "revision_lag_class",
                "vintage_date",
            ]
        )
    changed["delta"] = changed["value"] - prev.loc[changed.index]
    changed["lag_months"] = [
        _lag_months(p, v) for p, v in zip(changed["period"], changed["vintage_date"])
    ]
    changed["revision_lag_class"] = changed["lag_months"].map(_classify)
    return changed[
        ["period", "delta", "lag_months", "revision_lag_class", "vintage_date"]
    ].reset_index(drop=True)


# ------------------------------------------------------------------ #
# Standalone demo + figure generation
# ------------------------------------------------------------------ #
if __name__ == "__main__":
    import matplotlib as mpl
    import matplotlib.pyplot as plt
    mpl.use("Agg")
    mpl.rcParams.update({"font.family": "serif", "axes.grid": False,
                         "axes.spines.top": False, "axes.spines.right": False})

    from bitemporal.panel import load_unrate_panel
    from bitemporal.rtdsm import load_rtdsm_panel

    demo = load_unrate_panel(prefer_full=False).series
    payrolls = load_rtdsm_panel("payrolls")

    demo_sig = revision_signature(demo)
    payroll_sig = revision_events(payrolls)

    print(f"UNRATE demo revision events: {len(demo_sig)}")
    print(demo_sig["revision_lag_class"].value_counts().to_string())
    print(f"\nRTDSM payrolls revision events: {len(payroll_sig):,}")
    print(payroll_sig["revision_lag_class"].value_counts().to_string())

    markers = {"short_lag": "o", "medium_lag": "s", "long_lag": "^"}
    shades = {"short_lag": "#000000", "medium_lag": "#555555", "long_lag": "#999999"}
    labels  = {
        "short_lag": "Short lag (≤ 3 months)",
        "medium_lag":  "Medium lag (4–60 months)",
        "long_lag": "Long lag (> 60 months)",
    }

    fig, (ax_demo, ax_rtdsm) = plt.subplots(1, 2, figsize=(12, 5))

    for rtype, grp in demo_sig.groupby("revision_lag_class"):
        ax_demo.scatter(
            grp["lag_months"],
            grp["delta"],
            color=shades[rtype],
            marker=markers[rtype],
            s=55,
            zorder=3,
            label=labels[rtype],
        )
    ax_demo.axhline(0, color="#cccccc", lw=0.8)
    ax_demo.set_xlabel("Lag (months)")
    ax_demo.set_ylabel("Revision (Δ pp)")
    ax_demo.set_title(
        "UNRATE demo\n(26 events, ±0.1 pp only)",
        fontsize=10,
        fontweight="normal",
        pad=10,
    )
    ax_demo.legend(frameon=False, fontsize=8)

    for rtype, grp in payroll_sig.groupby("revision_lag_class"):
        ax_rtdsm.scatter(
            grp["lag_months"],
            grp["delta"],
            color=shades[rtype],
            marker=markers[rtype],
            s=8,
            alpha=0.12,
            zorder=3,
            label=labels[rtype],
        )
    ax_rtdsm.axhline(0, color="#cccccc", lw=0.8)
    ax_rtdsm.set_xlabel("Lag (months)")
    ax_rtdsm.set_ylabel("Revision (Δ thousands of jobs)")
    ax_rtdsm.set_title(
        f"RTDSM payrolls\n({len(payroll_sig):,} events, 739 vintages)",
        fontsize=10,
        fontweight="normal",
        pad=10,
    )
    ax_rtdsm.legend(frameon=False, fontsize=8)

    for ax in (ax_demo, ax_rtdsm):
        ax.spines["left"].set_position(("outward", 8))
        ax.spines["bottom"].set_position(("outward", 8))

    fig.suptitle(
        "Revision size vs. lag window",
        fontsize=11,
        fontweight="normal",
        y=1.02,
    )
    fig.tight_layout()
    out = FIGURES_DIR / "fig5_revision_signature.png"
    fig.savefig(out, dpi=130, bbox_inches="tight")
    print(f"\nwrote {out.relative_to(FIGURES_DIR.parent)}")
