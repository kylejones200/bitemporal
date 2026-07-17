"""
viewer.py
=========
Interactive as-of scrubber for UNRATE vintages.

Launch:
    bitemporal viewer
    # or: streamlit run src/bitemporal/viewer.py

Uses the densified cache when present (demo + live FRED via pandas_datareader).
Click "Refresh from FRED" to pull the current vintage — no API key::

    import pandas_datareader.data as web
    web.DataReader("UNRATE", "fred", …)
"""

from __future__ import annotations

import io

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from bitemporal.asof_backtest import leak_score, sahm_trigger
from bitemporal.panel import load_unrate_panel
from bitemporal.vintage_ensemble import VintageEnsemble

PRESETS = {
    "April 2020 (14.7 → 14.8)": "2020-05-08",
    "2018 first release": "2018-02-02",
    "2020 revision": "2020-05-08",
    "Latest in panel": None,
}


def _load(prefer_full: bool = True):
    return load_unrate_panel(prefer_full=prefer_full, ensure=False)


def main() -> None:
    st.set_page_config(
        page_title="bitemporal as-of viewer",
        layout="wide",
    )
    st.markdown(
        """
        <style>
        html, body, [class*="css"]  { font-family: Georgia, "Times New Roman", serif; }
        .block-container { padding-top: 1.5rem; }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.title("As-of viewer")
    st.caption(
        "Pick a knowledge date. See what the world believed then. "
        "Uncertainty belongs beside every point estimate."
    )

    col_a, col_b = st.columns([3, 1])
    with col_b:
        if st.button(
            "Refresh from FRED",
            help="pandas_datareader.data as web — current vintage, no API key",
        ):
            with st.spinner("Fetching current UNRATE via pandas_datareader…"):
                from bitemporal.panel import refresh_with_pandas_datareader

                refresh_with_pandas_datareader()
            st.cache_data.clear()
            st.rerun()

    @st.cache_data(show_spinner=False)
    def cached_panel(prefer_full: bool):
        panel = _load(prefer_full=prefer_full)
        return panel

    panel = cached_panel(True)
    series = panel.series
    vintages = series.vintages()
    vintage_dates = [pd.Timestamp(v).date() for v in vintages]

    with col_a:
        st.write(
            f"**{panel.source}** · {panel.n_vintages} vintages · "
            f"{panel.n_periods:,} periods · `{panel.path.name}`"
        )

    preset = st.selectbox("Preset", list(PRESETS.keys()), index=0)
    default_kd = PRESETS[preset]
    if default_kd is None:
        default_idx = len(vintage_dates) - 1
    else:
        target = pd.Timestamp(default_kd).date()
        default_idx = min(
            range(len(vintage_dates)),
            key=lambda i: abs((vintage_dates[i] - target).days),
        )

    knowledge = st.select_slider(
        "Knowledge date",
        options=vintage_dates,
        value=vintage_dates[default_idx],
        format_func=lambda d: d.isoformat(),
    )
    kd = knowledge.isoformat()

    snap = series.snapshot(kd)
    if snap.empty:
        st.warning("No observations were knowable on that date.")
        return

    # Window focused on where revision fan is visible
    start = pd.Timestamp("2013-01-01")
    end = min(pd.Timestamp("2021-01-01"), snap.index.max())
    window = snap[(snap.index >= start) & (snap.index <= end)]

    ensemble = VintageEnsemble(series)
    band = None
    # Band around first release for a representative recent revised month if any
    april = series.as_of("2020-04-01", kd)
    band_period = "2020-04-01"
    band = ensemble.uncertainty_band(band_period, level=0.95)

    score = leak_score(series)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Knowledge date", kd)
    m2.metric(
        "April 2020 as-of",
        "—" if april is None else f"{april:.1f}%",
    )
    m3.metric("Leak score", f"{score['leak_score_pp']:.3f} pp")
    m4.metric("Sahm flips", str(score["sahm_flips"]))

    fig, ax = plt.subplots(figsize=(11, 4.5))
    ax.plot(window.index, window.values, color="#111111", lw=2.0, label=f"as of {kd}")

    # Overlay earliest and latest vintages in the window for fan context
    early_kd = str(vintages[0].date())
    late_kd = str(vintages[-1].date())
    if early_kd != kd:
        early = series.snapshot(early_kd)
        early = early[(early.index >= start) & (early.index <= end)]
        ax.plot(
            early.index,
            early.values,
            color="#bbbbbb",
            lw=1.2,
            ls="--",
            label=f"as of {early_kd}",
        )
    if late_kd != kd:
        late = series.snapshot(late_kd)
        late = late[(late.index >= start) & (late.index <= end)]
        ax.plot(
            late.index,
            late.values,
            color="#666666",
            lw=1.2,
            label=f"as of {late_kd}",
        )

    if band is not None and april is not None:
        lo, hi = band
        ax.axhline(lo, color="#888888", lw=0.8, ls=":", label="95% revision interval")
        ax.axhline(hi, color="#888888", lw=0.8, ls=":")
        ax.scatter(
            [pd.Timestamp(band_period)],
            [april],
            color="#111111",
            zorder=5,
            s=36,
            label="April 2020 (as-of)",
        )

    ax.set_ylabel("Unemployment rate (%)")
    ax.set_title("What did we know then?")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(frameon=False, fontsize=8, loc="upper right")
    fig.tight_layout()
    st.pyplot(fig, clear_figure=True)
    plt.close(fig)

    # Sahm on this knowledge date
    sahm = sahm_trigger(snap)
    fired = sahm[sahm["triggered"]]
    left, right = st.columns(2)
    with left:
        st.subheader("Revision history · April 2020")
        hist = series.revision_history("2020-04-01")
        st.dataframe(
            hist.assign(vintage_date=hist["vintage_date"].dt.date),
            use_container_width=True,
            hide_index=True,
        )
        if band is not None:
            st.caption(
                f"Empirical 95% revision interval around first release: "
                f"[{band[0]:.2f}, {band[1]:.2f}]"
            )
    with right:
        st.subheader("Sahm rule as-of this date")
        st.write(f"Triggered months visible on {kd}: **{len(fired)}**")
        if not fired.empty:
            st.dataframe(
                fired.tail(8).reset_index().rename(columns={"index": "period"}),
                use_container_width=True,
                hide_index=True,
            )

    export = window.rename("unrate").reset_index()
    export.columns = ["period", "unrate"]
    export["knowledge_date"] = kd
    buf = io.StringIO()
    export.to_csv(buf, index=False)
    st.download_button(
        "Export as-of CSV",
        data=buf.getvalue(),
        file_name=f"unrate_asof_{kd}.csv",
        mime="text/csv",
    )


if __name__ == "__main__":
    main()
