"""make_fig3.py -- U.S. unemployment 1948-2025 with Sahm rule firing marks."""
from pathlib import Path
import matplotlib as mpl
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

import pandas as pd

from bitemporal.asof_backtest import sahm_trigger
from bitemporal.panel import load_unrate_panel

mpl.rcParams.update({"font.family": "serif", "axes.grid": False,
                     "axes.spines.top": False, "axes.spines.right": False})

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT  = REPO_ROOT / "figures" / "fig3_series_sahm.png"

s = load_unrate_panel(prefer_full=True).series
latest_vintage = s.vintages()[-1]
latest = s.snapshot(str(latest_vintage.date()))
sahm   = sahm_trigger(latest)
fired  = sahm[sahm["triggered"]]

fig, ax = plt.subplots(figsize=(11, 5))
ax.plot(latest.index, latest.values, color="black", lw=1.4)

# Tick marks below the x-axis for every month the Sahm rule fired
ymin = latest.min()
for period in fired.index:
    ax.annotate("", xy=(period, ymin - 0.6), xytext=(period, ymin - 1.2),
                arrowprops=dict(arrowstyle="-", color="#999999", lw=0.8))

ax.spines["left"].set_position(("outward", 8))
ax.spines["bottom"].set_position(("outward", 8))

# 50-year intervals + final year
ax.set_xticks([pd.Timestamp("1948-01-01"),
               pd.Timestamp("1998-01-01"),
               latest.index.max()])
ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
ax.set_ylabel("Unemployment rate (%)")
ax.set_title(f"U.S. unemployment, 1948–{latest.index.max():%Y}\n"
             "(tick marks: months the Sahm rule fired)",
             fontsize=11, fontweight="normal", pad=14)

fig.tight_layout()
fig.savefig(OUT, dpi=130)
print("wrote", OUT.relative_to(REPO_ROOT))
