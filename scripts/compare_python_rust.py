#!/usr/bin/env python3
"""
compare_python_rust.py
======================
Python <-> Rust parity harness for the bitemporal audit engine.

Runs both implementations against a battery of fixtures with identical
arguments and compares:

  * exit codes                      (exact)
  * verdict / counts / booleans     (exact)
  * file SHA-256 hashes             (exact)
  * metric floats                   (within tolerance)

Non-deterministic metadata (``generated_at``) is stripped before comparison.
Prints a structured diff on any mismatch and exits non-zero if any fixture
fails.

Usage::

    python scripts/compare_python_rust.py            # build release + run all
    python scripts/compare_python_rust.py --debug     # use the debug binary
    RUST_BIN=/path/to/bitemporal python scripts/compare_python_rust.py
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIX = REPO / "rust" / "tests" / "fixtures"
DEMO_PANEL = REPO / "data" / "unrate_vintages.csv"
MINI = FIX / "mini_panel.csv"

FLOAT_ABS_TOL = 1e-9
FLOAT_REL_TOL = 1e-9

# Fields excluded from semantic comparison (non-deterministic / cosmetic).
IGNORE_KEYS = {"generated_at"}


@dataclass
class Fixture:
    name: str
    predictions: Path
    panel: Path
    extra: list[str]
    expect_error: bool = False


FIXTURES: list[Fixture] = [
    Fixture("sample_backtest", REPO / "examples" / "sample_backtest.csv", DEMO_PANEL, ["--threshold", "4.8"]),
    Fixture("clean", FIX / "clean.csv", DEMO_PANEL, []),
    Fixture("revised_only", FIX / "revised_only.csv", MINI, ["--threshold", "4.0"]),
    Fixture("impossible_only", FIX / "impossible_only.csv", MINI, ["--threshold", "4.0"]),
    Fixture("mixed", FIX / "mixed.csv", MINI, ["--threshold", "4.0"]),
    Fixture("missing_outcomes", FIX / "missing_outcomes.csv", MINI, []),
    Fixture("single_class", FIX / "single_class.csv", MINI, []),
    Fixture("tied_scores", FIX / "tied_scores.csv", MINI, []),
    Fixture("missing_panel_periods", FIX / "missing_panel_periods.csv", MINI, ["--threshold", "4.0"]),
    Fixture("duplicate_panel", FIX / "dup_pred.csv", FIX / "dup_panel.csv", []),
    Fixture("aliases", FIX / "aliases.csv", MINI, []),
    Fixture("invalid_numbers", FIX / "invalid_numbers.csv", MINI, []),
    Fixture("nan_strings", FIX / "nan_strings.csv", MINI, []),
    Fixture("empty", FIX / "empty.csv", MINI, []),
    Fixture("invalid_dates", FIX / "invalid_dates.csv", MINI, [], expect_error=True),
]


def rust_binary(debug: bool) -> Path:
    if env := os.environ.get("RUST_BIN"):
        return Path(env)
    profile = "debug" if debug else "release"
    return REPO / "rust" / "target" / profile / "bitemporal"


def ensure_rust(debug: bool) -> Path:
    binary = rust_binary(debug)
    if os.environ.get("RUST_BIN"):
        return binary
    args = ["cargo", "build"]
    if not debug:
        args.append("--release")
    subprocess.run(args, cwd=REPO / "rust", check=True)
    return binary


def run_python(fx: Fixture) -> tuple[int, dict | None]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    # Force the Polars Python oracle (CLI otherwise prefers the Rust binary).
    env["BITEMPORAL_PYTHON_AUDIT"] = "1"
    cmd = [
        sys.executable, "-m", "bitemporal.cli", "audit", str(fx.predictions),
        "--panel", str(fx.panel), *fx.extra, "--json", "--strict",
    ]
    proc = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True)
    return proc.returncode, _maybe_json(proc.stdout)


def run_rust(binary: Path, fx: Fixture) -> tuple[int, dict | None]:
    cmd = [
        str(binary), "audit", str(fx.predictions),
        "--panel", str(fx.panel), *fx.extra, "--json", "--strict",
    ]
    proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
    return proc.returncode, _maybe_json(proc.stdout)


def _maybe_json(text: str) -> dict | None:
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _floats_close(a: float, b: float) -> bool:
    if math.isnan(a) and math.isnan(b):
        return True
    return math.isclose(a, b, rel_tol=FLOAT_REL_TOL, abs_tol=FLOAT_ABS_TOL)


def diff_semantic(py: dict, rs: dict, path: str = "") -> list[str]:
    """Return a list of human-readable differences (empty == parity)."""
    diffs: list[str] = []
    keys = (set(py) | set(rs)) - IGNORE_KEYS
    # schema_version is a Rust-only addition; skip it when Python lacks it.
    if "schema_version" in keys and "schema_version" not in py:
        keys.discard("schema_version")
    for k in sorted(keys):
        p = f"{path}.{k}" if path else k
        if k not in py:
            diffs.append(f"{p}: missing in python")
            continue
        if k not in rs:
            diffs.append(f"{p}: missing in rust")
            continue
        a, b = py[k], rs[k]
        # panel.path / input.path are invocation-relative but identical args;
        # compare as-is (they should match). If they ever diverge cosmetically,
        # this surfaces it explicitly.
        if isinstance(a, dict) and isinstance(b, dict):
            diffs.extend(diff_semantic(a, b, p))
        elif isinstance(a, float) or isinstance(b, float):
            if a is None or b is None:
                if a != b:
                    diffs.append(f"{p}: python={a!r} rust={b!r}")
            elif not _floats_close(float(a), float(b)):
                diffs.append(f"{p}: python={a!r} rust={b!r} (float mismatch)")
        else:
            if a != b:
                diffs.append(f"{p}: python={a!r} rust={b!r}")
    return diffs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--debug", action="store_true", help="use the debug Rust binary")
    args = ap.parse_args()

    binary = ensure_rust(args.debug)
    if not binary.exists():
        print(f"rust binary not found: {binary}", file=sys.stderr)
        return 1

    failures = 0
    for fx in FIXTURES:
        py_code, py_json = run_python(fx)
        rs_code, rs_json = run_rust(binary, fx)

        problems: list[str] = []
        if fx.expect_error:
            if py_code == 0 or rs_code == 0:
                problems.append(f"expected error exit; python={py_code} rust={rs_code}")
            if rs_code == 2 or py_code == 2:
                problems.append(f"error fixture must not exit 2; python={py_code} rust={rs_code}")
        else:
            if py_code != rs_code:
                problems.append(f"exit code: python={py_code} rust={rs_code}")
            if py_json is None or rs_json is None:
                problems.append(f"missing JSON: python={py_json is not None} rust={rs_json is not None}")
            else:
                problems.extend(diff_semantic(py_json, rs_json))

        status = "OK  " if not problems else "FAIL"
        print(f"[{status}] {fx.name}")
        if problems:
            failures += 1
            for pr in problems:
                print(f"        - {pr}")

    print()
    total = len(FIXTURES)
    print(f"{total - failures}/{total} fixtures at parity")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
