#!/usr/bin/env python3
"""
bench_python_rust.py
====================
Reproducible performance comparison between the Python and Rust audit engines.

Generates panel + prediction datasets (small / medium / large), runs both
engines end-to-end (parse + index + audit + attest — file parsing time is NOT
hidden), and records wall-clock time, peak resident memory, rows/second, and a
per-phase breakdown.

Writes a Markdown table to ``docs/rust-port/benchmark.md``.

Usage::

    python scripts/bench_python_rust.py                 # small + medium + large
    python scripts/bench_python_rust.py --sizes small medium
    python scripts/bench_python_rust.py --skip-python-large   # rust-only 1M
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

# Kept within pandas' nanosecond timestamp bounds (< year 2262).
N_PERIODS = 1200
VINTAGE_OFFSETS = [1, 2, 3, 6, 12, 24, 36, 60]  # months after the period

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
            # decision date lands somewhere in [0, 70] months after the period,
            # producing a mix of impossible / revised / clean rows.
            dd_off = i % 70
            dy, dm = add_months(py, pm, dd_off)
            base = 3.0 + (p % 100) * 0.01
            used = round(base + 0.05, 4)
            fh.write(f"{dy:04d}-{dm:02d}-01,{py:04d}-{pm:02d}-01,{used},{i % 2}\n")


def parse_peak_rss(stderr: str) -> int | None:
    # macOS /usr/bin/time -l: "<bytes>  maximum resident set size"
    m = re.search(r"(\d+)\s+maximum resident set size", stderr)
    if m:
        return int(m.group(1))
    # GNU /usr/bin/time -v: "Maximum resident set size (kbytes): N"
    m = re.search(r"Maximum resident set size \(kbytes\):\s+(\d+)", stderr)
    if m:
        return int(m.group(1)) * 1024
    return None


def time_cmd(cmd: list[str], env: dict | None = None) -> tuple[float, int | None, int]:
    """Run under /usr/bin/time to capture peak RSS; return (wall_s, rss_bytes, code)."""
    wrapped = ["/usr/bin/time", "-l", *cmd] if sys.platform == "darwin" else ["/usr/bin/time", "-v", *cmd]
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


def python_phase_timing(preds: Path, panel: Path) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    code = (
        "import time,json,sys;"
        "from bitemporal.panel import series_from_csv;"
        "from bitemporal.audit import load_audit_frame, audit_features, build_attestation, attestation_json;"
        f"t0=time.perf_counter();s=series_from_csv({str(panel)!r});t1=time.perf_counter();"
        f"df=load_audit_frame({str(preds)!r});t2=time.perf_counter();"
        "r=audit_features(s,df,threshold=4.0);t3=time.perf_counter();"
        f"att=build_attestation(r,input_path={str(preds)!r},panel_path={str(panel)!r});j=attestation_json(att);t4=time.perf_counter();"
        "print(json.dumps({'panel_build_ms':(t1-t0)*1000,'input_ms':(t2-t1)*1000,'audit_ms':(t3-t2)*1000,'attest_ms':(t4-t3)*1000,'total_ms':(t4-t0)*1000,'n_rows':r.n_rows}))"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env, capture_output=True, text=True)
    for line in proc.stdout.splitlines():
        if line.strip().startswith("{"):
            return json.loads(line)
    sys.stderr.write(proc.stderr)
    return {}


def fmt_mb(rss: int | None) -> str:
    return f"{rss / 1e6:.1f} MB" if rss else "n/a"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", nargs="+", default=["small", "medium", "large"])
    ap.add_argument("--skip-python-large", action="store_true")
    args = ap.parse_args()

    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cargo", "build", "--release"], cwd=REPO / "rust", check=True)
    binary = REPO / "rust" / "target" / "release" / "bitemporal"

    panel = BENCH_DIR / "panel_bench.csv"
    print("generating panel ...", flush=True)
    n_facts = gen_panel(panel)

    py_env = dict(os.environ)
    py_env["PYTHONPATH"] = str(REPO / "src")

    rows = []
    for size in args.sizes:
        n = SIZES[size]
        preds = BENCH_DIR / f"preds_{size}.csv"
        print(f"generating {size} predictions ({n:,}) ...", flush=True)
        gen_predictions(preds, n)

        rust_cmd = [str(binary), "audit", str(preds), "--panel", str(panel), "--threshold", "4.0", "--json"]
        py_cmd = [sys.executable, "-m", "bitemporal.cli", "audit", str(preds), "--panel", str(panel), "--threshold", "4.0", "--json"]

        print(f"  rust  {size} ...", flush=True)
        r_wall, r_rss, r_code = time_cmd(rust_cmd)
        r_phase = rust_phase_timing(binary, preds, panel)

        run_python = not (size == "large" and args.skip_python_large)
        if run_python:
            print(f"  python {size} ...", flush=True)
            p_wall, p_rss, p_code = time_cmd(py_cmd, env=py_env)
            p_phase = python_phase_timing(preds, panel)
        else:
            p_wall, p_rss, p_code, p_phase = None, None, None, {}

        rows.append({
            "size": size, "n": n, "n_facts": n_facts,
            "rust": {"wall": r_wall, "rss": r_rss, "code": r_code, "phase": r_phase},
            "python": {"wall": p_wall, "rss": p_rss, "code": p_code, "phase": p_phase},
        })

    write_report(rows)
    print(f"\nwrote {OUT_MD}")
    return 0


def write_report(rows: list[dict]) -> None:
    lines = ["# Rust vs Python Benchmark", ""]
    lines.append(f"- Machine: {platform.platform()}")
    lines.append(f"- CPU: {platform.processor() or platform.machine()}")
    lines.append(f"- Python: {platform.python_version()}")
    lines.append(f"- Panel: {rows[0]['n_facts']:,} facts ({N_PERIODS:,} periods x {len(VINTAGE_OFFSETS)} vintages)")
    lines.append("- End-to-end wall clock includes CSV parsing, panel indexing, audit, and attestation.")
    lines.append("")
    lines.append("| size | rows | engine | wall (s) | rows/s | peak RSS | panel build (ms) | audit (ms) |")
    lines.append("|------|------|--------|----------|--------|----------|------------------|------------|")
    for r in rows:
        for eng in ("python", "rust"):
            e = r[eng]
            if e["wall"] is None:
                lines.append(f"| {r['size']} | {r['n']:,} | {eng} | n/a (skipped) | | | | |")
                continue
            rps = r["n"] / e["wall"] if e["wall"] else 0
            ph = e["phase"]
            lines.append(
                f"| {r['size']} | {r['n']:,} | {eng} | {e['wall']:.3f} | {rps:,.0f} | {fmt_mb(e['rss'])} | "
                f"{ph.get('panel_build_ms', float('nan')):.1f} | {ph.get('audit_ms', float('nan')):.1f} |"
            )
    lines.append("")
    lines.append("## Speedup & memory (end-to-end)")
    lines.append("")
    lines.append("| size | speedup (python/rust) | rust RSS / python RSS |")
    lines.append("|------|----------------------|-----------------------|")
    for r in rows:
        p, rs = r["python"], r["rust"]
        if p["wall"] and rs["wall"]:
            speed = p["wall"] / rs["wall"]
            mem = (rs["rss"] / p["rss"]) if (rs["rss"] and p["rss"]) else float("nan")
            lines.append(f"| {r['size']} | {speed:.1f}x | {mem:.2f} |")
        else:
            lines.append(f"| {r['size']} | n/a | n/a |")
    lines.append("")
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
