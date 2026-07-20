#!/usr/bin/env python3
"""
bench_rust.py
=============
Rust-first performance validation for the audit engine.

Generates panel + prediction datasets (small / medium / large), runs the
**native Rust** binary end-to-end (parse + index + audit + attest), and
records wall-clock time, peak resident memory, and rows/second.

Optionally compares against the Polars Python oracle (``--compare-python``)
on small/medium only — never required for the completion gate.

Usage::

    python scripts/bench_rust.py
    python scripts/bench_rust.py --sizes small medium large
    python scripts/bench_rust.py --compare-python   # Polars oracle, small+medium
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BENCH_DIR = REPO / "rust" / "target" / "bench-data"
OUT_MD = REPO / "docs" / "rust-port" / "benchmark.md"

# Kept within safe date ranges for both engines.
N_PERIODS = 1200
VINTAGE_OFFSETS = [1, 2, 3, 6, 12, 24, 36, 60]
SIZES = {"small": 16, "medium": 100_000, "large": 1_000_000}


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    idx = (year * 12 + (month - 1)) + delta
    return idx // 12, idx % 12 + 1


def gen_panel(path: Path) -> int:
    lines = ["period,vintage_date,unrate"]
    for p in range(N_PERIODS):
        py, pm = add_months(2000, 1, p)
        base = 3.0 + (p % 100) * 0.01
        for k, off in enumerate(VINTAGE_OFFSETS):
            vy, vm = add_months(py, pm, off)
            val = round(base + 0.1 * k, 4)
            lines.append(f"{py:04d}-{pm:02d}-01,{vy:04d}-{vm:02d}-01,{val}")
    path.write_text("\n".join(lines) + "\n")
    return len(lines) - 1


def gen_predictions(path: Path, n: int) -> None:
    with path.open("w") as fh:
        fh.write("decision_date,period,used_value,outcome\n")
        for i in range(n):
            p = i % N_PERIODS
            py, pm = add_months(2000, 1, p)
            dd_off = i % 70
            dy, dm = add_months(py, pm, dd_off)
            base = 3.0 + (p % 100) * 0.01
            used = round(base + 0.05, 4)
            fh.write(f"{dy:04d}-{dm:02d}-01,{py:04d}-{pm:02d}-01,{used},{i % 2}\n")


def parse_peak_rss(stderr: str) -> int | None:
    m = re.search(r"(\d+)\s+maximum resident set size", stderr)
    if m:
        return int(m.group(1))
    m = re.search(r"Maximum resident set size \(kbytes\):\s+(\d+)", stderr)
    if m:
        return int(m.group(1)) * 1024
    return None


def time_cmd(cmd: list[str], env: dict | None = None) -> tuple[float, int | None, int]:
    wrapped = (
        ["/usr/bin/time", "-l", *cmd]
        if sys.platform == "darwin"
        else ["/usr/bin/time", "-v", *cmd]
    )
    start = time.perf_counter()
    proc = subprocess.run(wrapped, cwd=REPO, env=env, capture_output=True, text=True)
    wall = time.perf_counter() - start
    return wall, parse_peak_rss(proc.stderr), proc.returncode


def rust_phase_timing(binary: Path, preds: Path, panel: Path) -> dict:
    env = dict(os.environ)
    env["BITEMPORAL_TIMING"] = "1"
    cmd = [str(binary), "audit", str(preds), "--panel", str(panel), "--threshold", "4.0"]
    proc = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True)
    for line in proc.stderr.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                pass
    return {}


def fmt_mb(rss: int | None) -> str:
    return f"{rss / 1e6:.1f} MB" if rss else "n/a"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", nargs="+", default=["small", "medium", "large"])
    ap.add_argument(
        "--compare-python",
        action="store_true",
        help="Also time the Polars Python oracle (small/medium only)",
    )
    args = ap.parse_args()

    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    binary = REPO / "rust" / "target" / "release" / "bitemporal"
    if not binary.exists():
        subprocess.run(["cargo", "build", "--release"], cwd=REPO / "rust", check=True)

    panel = BENCH_DIR / "panel_bench.csv"
    print("generating panel ...", flush=True)
    n_facts = gen_panel(panel)

    rows = []
    for size in args.sizes:
        n = SIZES[size]
        preds = BENCH_DIR / f"preds_{size}.csv"
        print(f"generating {size} predictions ({n:,}) ...", flush=True)
        gen_predictions(preds, n)

        rust_cmd = [
            str(binary), "audit", str(preds),
            "--panel", str(panel), "--threshold", "4.0", "--json",
        ]
        print(f"  rust {size} ...", flush=True)
        r_wall, r_rss, r_code = time_cmd(rust_cmd)
        r_phase = rust_phase_timing(binary, preds, panel)

        p_wall = p_rss = p_code = None
        p_phase: dict = {}
        if args.compare_python and size != "large":
            print(f"  polars-python {size} ...", flush=True)
            env = dict(os.environ)
            env["PYTHONPATH"] = str(REPO / "src")
            env["BITEMPORAL_PYTHON_AUDIT"] = "1"
            py_cmd = [
                sys.executable, "-m", "bitemporal.cli", "audit", str(preds),
                "--panel", str(panel), "--threshold", "4.0", "--json",
            ]
            p_wall, p_rss, p_code = time_cmd(py_cmd, env=env)

        rows.append({
            "size": size, "n": n, "n_facts": n_facts,
            "rust": {"wall": r_wall, "rss": r_rss, "code": r_code, "phase": r_phase},
            "python": {"wall": p_wall, "rss": p_rss, "code": p_code, "phase": p_phase},
        })

    write_report(rows, compared=args.compare_python)
    print(f"\nwrote {OUT_MD}")
    return 0


def write_report(rows: list[dict], *, compared: bool) -> None:
    lines = ["# Rust audit engine — benchmarks", ""]
    lines.append(f"- Machine: {platform.platform()}")
    lines.append(f"- CPU: {platform.processor() or platform.machine()}")
    lines.append(f"- Panel: {rows[0]['n_facts']:,} facts ({N_PERIODS:,} periods × {len(VINTAGE_OFFSETS)} vintages)")
    lines.append("- Engine under test: **native Rust** (`rust/target/release/bitemporal`)")
    lines.append("- End-to-end wall clock includes CSV parsing, panel indexing, audit, and attestation.")
    if compared:
        lines.append("- Optional comparison: Polars Python oracle (`BITEMPORAL_PYTHON_AUDIT=1`).")
    lines.append("")
    lines.append("| size | rows | engine | wall (s) | rows/s | peak RSS | panel build (ms) | audit (ms) |")
    lines.append("|------|------|--------|----------|--------|----------|------------------|------------|")
    for r in rows:
        for eng in ("rust", "python"):
            e = r[eng]
            if e["wall"] is None:
                if eng == "python":
                    continue
                lines.append(f"| {r['size']} | {r['n']:,} | {eng} | n/a | | | | |")
                continue
            rps = r["n"] / e["wall"] if e["wall"] else 0
            ph = e["phase"]
            lines.append(
                f"| {r['size']} | {r['n']:,} | {eng} | {e['wall']:.3f} | {rps:,.0f} | {fmt_mb(e['rss'])} | "
                f"{ph.get('panel_build_ms', float('nan')):.1f} | {ph.get('audit_ms', float('nan')):.1f} |"
            )
    lines.append("")
    if compared:
        lines.append("## Speedup & memory (Rust vs Polars Python)")
        lines.append("")
        lines.append("| size | speedup (python/rust) | rust RSS / python RSS |")
        lines.append("|------|----------------------|-----------------------|")
        for r in rows:
            p, rs = r["python"], r["rust"]
            if p["wall"] and rs["wall"]:
                speed = p["wall"] / rs["wall"]
                mem = (rs["rss"] / p["rss"]) if (rs["rss"] and p["rss"]) else float("nan")
                lines.append(f"| {r['size']} | {speed:.1f}x | {mem:.2f} |")
    lines.append("")
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
