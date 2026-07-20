"""
revision_stats.py
=================
Statistical characterization of the revision process.

The central question: is revision random noise or structured signal?

Four functions, four angles of attack:

    revision_distribution(series)             -- mean, std, skew, Gaussian fit
    directional_bias(series)                  -- binomial test for up/down skew
    revision_autocorrelation(series, max_lag) -- Ljung-Box test on revision sequence
    confidence_band(series, knowledge_date)   -- empirical CI around current snapshot

The three-vintage UNRATE panel in this repo produces 26 revision events, all
with |delta| = 0.1pp -- the BLS reporting precision. The distribution is
discrete ({-0.1, +0.1}), not Gaussian. Every function reports that honestly.
The full FRED vintage history (ALFRED) would provide hundreds of revision events
across a continuous range and power genuine distributional tests.
"""

from __future__ import annotations

from typing import Optional

import numpy as np
import polars as pl
import scipy.stats as stats

from bitemporal._paths import DATA_DIR, FIGURES_DIR
from bitemporal.revision_taxonomy import revision_signature
from bitemporal.series import BitemporalSeries


def revision_distribution(series: BitemporalSeries) -> dict:
    """Descriptive statistics and Gaussian fit for all signed revision deltas."""
    sig = revision_signature(series)
    if sig.height == 0:
        return {}
    deltas = np.array(sig["delta"].drop_nulls().to_list(), dtype=float)
    n = len(deltas)
    mu, sigma = stats.norm.fit(deltas)
    if n >= 8:
        norm_stat, norm_p = stats.normaltest(deltas)
    else:
        norm_stat, norm_p = float("nan"), float("nan")
    return {
        "n": n,
        "mean": float(np.mean(deltas)),
        "std": float(np.std(deltas)),
        "skew": float(stats.skew(deltas)),
        "kurtosis": float(stats.kurtosis(deltas)),
        "norm_fit_mu": float(mu),
        "norm_fit_sigma": float(sigma),
        "normality_stat": float(norm_stat),
        "normality_p": float(norm_p),
        "deltas": deltas,
    }


def directional_bias(series: BitemporalSeries) -> dict:
    """Two-sided binomial test: are revisions more likely to be positive or negative?"""
    sig = revision_signature(series)
    if sig.height == 0:
        return {}
    deltas = sig["delta"].drop_nulls()
    n_pos = int((deltas > 0).sum())
    n_neg = int((deltas < 0).sum())
    n_zero = int((deltas == 0).sum())
    n_total = n_pos + n_neg
    if n_total == 0:
        return {"n_positive": 0, "n_negative": 0, "n_zero": n_zero,
                "fraction_positive": float("nan"), "p_value": float("nan"),
                "statistic": float("nan"), "bias_direction": "none"}
    result = stats.binomtest(n_pos, n_total, p=0.5, alternative="two-sided")
    return {
        "n_positive": n_pos,
        "n_negative": n_neg,
        "n_zero": n_zero,
        "fraction_positive": n_pos / n_total,
        "p_value": float(result.pvalue),
        "statistic": float(result.statistic),
        "bias_direction": (
            "positive" if n_pos > n_neg else
            "negative" if n_neg > n_pos else
            "none"
        ),
    }


def revision_autocorrelation(
    series: BitemporalSeries,
    max_lag: int = 5,
) -> pl.DataFrame:
    """Ljung-Box test for autocorrelation in the period-ordered revision sequence."""
    from statsmodels.stats.diagnostic import acorr_ljungbox

    sig = revision_signature(series)
    if sig.height == 0:
        return pl.DataFrame()
    deltas = np.array(sig.sort("period")["delta"].to_list(), dtype=float)
    n = len(deltas)
    effective_max = min(max_lag, max(1, n // 4))
    if n < effective_max + 2:
        return pl.DataFrame()
    lags = list(range(1, effective_max + 1))
    lb = acorr_ljungbox(deltas, lags=lags, return_df=True)
    return pl.from_pandas(lb.reset_index()).rename({"index": "lag"})


def confidence_band(
    series: BitemporalSeries,
    knowledge_date: str,
    level: float = 0.95,
) -> pl.DataFrame:
    """Empirical CI around every value in the current snapshot."""
    dist = revision_distribution(series)
    if not dist:
        return pl.DataFrame()
    deltas = dist["deltas"]
    alpha = 1 - level
    q_low = float(np.quantile(deltas, alpha / 2))
    q_high = float(np.quantile(deltas, 1 - alpha / 2))
    snap = series.snapshot(knowledge_date)
    return snap.rename({"value": "point_estimate"}).with_columns(
        (pl.col("point_estimate") + q_low).alias("lower"),
        (pl.col("point_estimate") + q_high).alias("upper"),
        pl.lit(q_low).alias("q_low"),
        pl.lit(q_high).alias("q_high"),
        pl.lit(level).alias("level"),
    )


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
    from bitemporal.revision_taxonomy import revision_events
    from bitemporal.rtdsm import load_rtdsm_panel

    unrate = load_unrate_panel(prefer_full=False).series
    inflation = load_rtdsm_panel("inflation")

    dist = revision_distribution(unrate)
    bias = directional_bias(unrate)
    acf  = revision_autocorrelation(unrate)
    infl_events = revision_events(inflation)
    infl_deltas = infl_events["delta"].dropna().values

    print("=== UNRATE revision distribution ===")
    print(f"  n           : {dist['n']}")
    print(f"  mean        : {dist['mean']:+.4f} pp")
    print(f"  std         : {dist['std']:.4f} pp")
    print(f"  Gaussian fit: μ={dist['norm_fit_mu']:+.4f}, σ={dist['norm_fit_sigma']:.4f}")
    print(f"  Normality   : stat={dist['normality_stat']:.3f}, p={dist['normality_p']:.4f}")
    print()
    print("=== Directional bias (UNRATE demo) ===")
    print(f"  binomial p-value  : {bias['p_value']:.4f}")
    print()
    print(f"=== RTDSM inflation event deltas: n={len(infl_deltas):,} ===")

    fig, (ax_demo, ax_rtdsm) = plt.subplots(1, 2, figsize=(12, 5))

    deltas = dist["deltas"]
    n_neg = (deltas < 0).sum()
    n_pos = (deltas > 0).sum()
    ax_demo.bar([-0.1], [n_neg], width=0.04, color="black", label=f"Downward ({n_neg})")
    ax_demo.bar([+0.1], [n_pos], width=0.04, color="#888888", label=f"Upward ({n_pos})")
    x = np.linspace(-0.25, 0.25, 300)
    pdf = stats.norm.pdf(x, dist["norm_fit_mu"], dist["norm_fit_sigma"])
    scale = dist["n"] * 0.04
    ax_demo.plot(
        x,
        pdf * scale,
        color="#444444",
        lw=1.5,
        ls="--",
        label=f"Gaussian fit (μ={dist['norm_fit_mu']:+.3f})",
    )
    ax_demo.set_xlim(-0.25, 0.25)
    ax_demo.set_xlabel("Revision delta (pp)")
    ax_demo.set_ylabel("Count")
    ax_demo.set_title("UNRATE demo\n(discrete ±0.1 pp)", fontsize=10, fontweight="normal", pad=10)
    ax_demo.legend(frameon=False, fontsize=8)

    ax_rtdsm.hist(infl_deltas, bins=40, color="black", edgecolor="white", lw=0.4)
    ax_rtdsm.axvline(0, color="#cccccc", lw=0.8)
    ax_rtdsm.set_xlabel("Event-level revision delta (index points)")
    ax_rtdsm.set_ylabel("Count")
    ax_rtdsm.set_title(
        f"RTDSM inflation\n({len(infl_deltas):,} events, 332 vintages)",
        fontsize=10,
        fontweight="normal",
        pad=10,
    )

    for ax in (ax_demo, ax_rtdsm):
        ax.spines["left"].set_position(("outward", 8))
        ax.spines["bottom"].set_position(("outward", 8))

    fig.suptitle(
        "Revision is not one distribution",
        fontsize=11,
        fontweight="normal",
        y=1.02,
    )
    fig.tight_layout()
    out = FIGURES_DIR / "fig8_revision_distribution.png"
    fig.savefig(out, dpi=130, bbox_inches="tight")
    print(f"\nwrote {out.relative_to(FIGURES_DIR.parent)}")
