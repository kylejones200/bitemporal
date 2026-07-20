"""
cli.py
======
Command-line entry point for the bitemporal toolkit.

    bitemporal audit     # leak-audit a backtest/feature table + attestation
    bitemporal leak      # print look-ahead bias / Sahm flip score
    bitemporal viewer    # launch the Streamlit as-of scrubber
    bitemporal fetch     # densify UNRATE via pandas_datareader (no API key)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def _cmd_leak(args: argparse.Namespace) -> int:
    from bitemporal.asof_backtest import leak_score
    from bitemporal.panel import load_unrate_panel

    panel = load_unrate_panel(
        path=args.csv, prefer_full=not args.demo, ensure=args.ensure
    )
    score = leak_score(
        panel.series, early_vintage=args.early, late_vintage=args.late
    )

    if args.json:
        print(
            json.dumps(
                {
                    "panel": {
                        "source": panel.source,
                        "path": str(panel.path),
                        "n_vintages": panel.n_vintages,
                        "n_periods": panel.n_periods,
                    },
                    **score,
                },
                indent=2,
            )
        )
        return 0

    print(
        f"panel          {panel.source}  "
        f"({panel.n_vintages} vintages, {panel.n_periods} periods)"
    )
    print(f"window         {score['early_vintage']}  →  {score['late_vintage']}")
    print()
    print(f"LEAK SCORE     {score['leak_score_pp']:.4f} pp")
    print(
        f"               mean |latest − as-known| over {score['n_periods']} "
        "overlapping months"
    )
    print()
    print(f"revised months {score['n_revised']}")
    print(f"max |leak|     {score['max_abs_leak_pp']:.4f} pp")
    print(f"Sahm flips     {score['sahm_flips']}")
    if score["sahm_flip_months"]:
        shown = ", ".join(score["sahm_flip_months"][:12])
        print(f"flip months    {shown}")
        extra = len(score["sahm_flip_months"]) - 12
        if extra > 0:
            print(f"               … +{extra} more")
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    # Production path: native Rust engine. Keep Python only as an explicit
    # oracle fallback (BITEMPORAL_PYTHON_AUDIT=1) for parity harnesses.
    import os

    from bitemporal._rust_bin import run_rust_audit

    if os.environ.get("BITEMPORAL_PYTHON_AUDIT") != "1":
        # Rebuild argv for the Rust CLI (same flags as this parser).
        rust_argv = ["audit", args.input]
        if args.panel:
            rust_argv.extend(["--panel", args.panel])
        if args.demo:
            rust_argv.append("--demo")
        if args.threshold is not None:
            rust_argv.extend(["--threshold", str(args.threshold)])
        if args.lower_triggers:
            rust_argv.append("--lower-triggers")
        if args.attest:
            rust_argv.extend(["--attest", args.attest])
        if args.detail:
            rust_argv.extend(["--detail", args.detail])
        if args.strict:
            rust_argv.append("--strict")
        if args.json:
            rust_argv.append("--json")
        code = run_rust_audit(rust_argv)
        if code is not None:
            return int(code)
        print(
            "warning: Rust bitemporal binary not found; "
            "build with `cargo build --release --manifest-path rust/Cargo.toml` "
            "or set BITEMPORAL_BIN. Falling back to Python oracle.",
            file=sys.stderr,
        )

    from bitemporal.audit import (
        attestation_json,
        audit_features,
        build_attestation,
        format_report,
        load_audit_frame,
    )
    from bitemporal.panel import load_unrate_panel

    panel = load_unrate_panel(path=args.panel, prefer_full=not args.demo)
    df = load_audit_frame(args.input)
    result = audit_features(
        panel.series,
        df,
        threshold=args.threshold,
        higher_triggers=not args.lower_triggers,
    )

    panel_label = f"{panel.source} ({panel.n_vintages} vintages)"
    if not args.json:
        print(format_report(result, panel_label=panel_label))

    attestation = build_attestation(
        result,
        input_path=args.input,
        panel_source=panel.source,
        panel_path=panel.path,
        panel_n_vintages=panel.n_vintages,
    )

    if args.json:
        print(attestation_json(attestation))

    if args.attest:
        Path(args.attest).write_text(attestation_json(attestation))
        if not args.json:
            print(f"\nattestation written -> {args.attest}")

    if args.detail:
        result.detail.write_csv(args.detail)
        if not args.json:
            print(f"row-level detail written -> {args.detail}")

    # Non-zero exit on FAIL so CI / governance gates can block on leaks.
    if args.strict and not result.passed:
        return 2
    return 0


def _cmd_fetch(args: argparse.Namespace) -> int:
    import os

    from bitemporal.fetch_vintages import REVISION_SERIES, fetch_alfred_corpus, fetch_fred
    from bitemporal.panel import (
        ensure_full_panel,
        refresh_with_alfred,
        refresh_with_pandas_datareader,
    )

    if args.rtdsm:
        from bitemporal.rtdsm import BENCHMARK, corpus_summary, fetch_benchmark

        keys = (
            [s.strip().lower() for s in args.series.split(",") if s.strip()]
            if args.series
            else None
        )
        label = (
            ", ".join(keys)
            if keys
            else f"{len(BENCHMARK)} benchmark series"
        )
        print(f"Fetching Philly Fed RTDSM ({label}) …")
        fetch_benchmark(keys)
        print(corpus_summary(keys).to_string(index=False))
        return 0

    if args.corpus and args.alfred:
        series = (
            [s.strip().upper() for s in args.series.split(",") if s.strip()]
            if args.series
            else list(REVISION_SERIES)
        )
        if not os.environ.get("FRED_API_KEY"):
            print(
                "FRED_API_KEY is required for --corpus --alfred "
                "(or use --corpus alone for keyless pandas_datareader pulls)",
                file=sys.stderr,
            )
            return 1
        print(
            f"Fetching ALFRED corpus ({len(series)} series) "
            f"via vintagedates + batched observations …"
        )
        fetch_alfred_corpus(
            series,
            vintage_start=args.vintage_start,
            batch_size=args.batch_size,
        )
        return 0

    if args.corpus:
        series = (
            [s.strip().upper() for s in args.series.split(",") if s.strip()]
            if args.series
            else list(REVISION_SERIES)
        )
        print(
            f"Fetching {len(series)} FRED series via "
            "pandas_datareader.data as web (no API key) …"
        )
        from bitemporal._paths import DATA_DIR

        out_dir = DATA_DIR / "fred"
        out_dir.mkdir(parents=True, exist_ok=True)
        frame = fetch_fred(series)
        path = out_dir / "revision_series_latest.csv"
        frame.to_csv(path)
        print(f"wrote {frame.shape[0]:,} periods × {frame.shape[1]} series -> {path}")
        print(
            "Note: this is the *current* vintage only. "
            "For revision history: bitemporal fetch --rtdsm"
        )
        return 0

    if args.alfred:
        if not os.environ.get("FRED_API_KEY"):
            print(
                "FRED_API_KEY is required for --alfred "
                "(https://fred.stlouisfed.org/docs/api/api_key.html)\n"
                "Default FRED path needs no key: bitemporal fetch --force",
                file=sys.stderr,
            )
            return 1
        print(
            "Refreshing UNRATE via ALFRED vintagedates "
            f"(batch_size={args.batch_size}) …"
        )
        panel = refresh_with_alfred(
            vintage_start=args.vintage_start,
            batch_size=args.batch_size,
        )
    elif args.force or args.demo_refresh:
        print(
            "Refreshing UNRATE via pandas_datareader.data as web "
            "(no API key) …"
        )
        panel = refresh_with_pandas_datareader()
    else:
        panel = ensure_full_panel(force=False, allow_network=True)
        if panel.source in {"alfred", "full_cache", "pandas_datareader"}:
            print(f"using cached panel ({panel.source}) -> {panel.path}")
        else:
            print(f"Refreshed UNRATE ({panel.source}).")

    print(
        f"wrote {panel.n_facts:,} facts across {panel.n_vintages} vintages "
        f"({panel.source}) -> {panel.path}"
    )
    return 0


def _cmd_viewer(args: argparse.Namespace) -> int:
    try:
        import streamlit  # noqa: F401
    except ImportError:
        print(
            "Streamlit is required for the viewer.\n"
            "  pip install -e '.[viewer]'\n"
            "or: pip install streamlit",
            file=sys.stderr,
        )
        return 1

    app = Path(__file__).resolve().parent / "viewer.py"
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(app),
        "--server.headless",
        "true",
    ]
    if args.port:
        cmd.extend(["--server.port", str(args.port)])
    return subprocess.call(cmd)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bitemporal",
        description="Bitemporal time series: as-of queries, leak scores, live viewer.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    audit = sub.add_parser(
        "audit",
        help="Leak-audit a backtest/feature table against a bitemporal panel",
    )
    audit.add_argument("input", type=str, help="Predictions/features CSV to audit")
    audit.add_argument(
        "--panel", type=str, default=None, help="Bitemporal panel CSV (default: UNRATE)"
    )
    audit.add_argument(
        "--demo", action="store_true", help="Force bundled demo panel as truth source"
    )
    audit.add_argument(
        "--threshold",
        type=float,
        default=None,
        help="Turn the feature into a trigger rule (value >= threshold)",
    )
    audit.add_argument(
        "--lower-triggers",
        action="store_true",
        help="Trigger fires when value <= threshold instead of >=",
    )
    audit.add_argument(
        "--attest", type=str, default=None, help="Write JSON attestation to this path"
    )
    audit.add_argument(
        "--detail", type=str, default=None, help="Write row-level audit CSV to this path"
    )
    audit.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero when the audit fails (for CI/governance gates)",
    )
    audit.add_argument("--json", action="store_true", help="Emit attestation JSON only")
    audit.set_defaults(func=_cmd_audit)

    leak = sub.add_parser(
        "leak", help="Score look-ahead bias between two knowledge dates"
    )
    leak.add_argument("--csv", type=str, default=None, help="Explicit panel CSV")
    leak.add_argument("--early", type=str, default=None, help="Early knowledge date")
    leak.add_argument("--late", type=str, default=None, help="Late knowledge date")
    leak.add_argument("--demo", action="store_true", help="Force bundled demo panel")
    leak.add_argument(
        "--ensure",
        action="store_true",
        help="Densify via pandas_datareader if no full cache",
    )
    leak.add_argument("--json", action="store_true", help="Machine-readable output")
    leak.set_defaults(func=_cmd_leak)

    fetch = sub.add_parser(
        "fetch",
        help=(
            "Refresh FRED data via pandas_datareader (no API key); "
            "optional --alfred / --rtdsm for full vintage histories"
        ),
    )
    fetch.add_argument(
        "--force",
        action="store_true",
        help="Re-fetch UNRATE via pandas_datareader even if a cache exists",
    )
    fetch.add_argument(
        "--alfred",
        action="store_true",
        help="Optional: full ALFRED vintagedates pull (requires FRED_API_KEY)",
    )
    fetch.add_argument(
        "--demo-refresh",
        action="store_true",
        help="Same as --force: densify the 5-vintage demo via pandas_datareader",
    )
    fetch.add_argument(
        "--corpus",
        action="store_true",
        help=(
            "Fetch revision-prone FRED series via pandas_datareader (current "
            "vintage). Combine with --alfred for full ALFRED vintage histories."
        ),
    )
    fetch.add_argument(
        "--rtdsm",
        action="store_true",
        help="Fetch the Philly Fed RTDSM benchmark corpus into data/rtdsm/",
    )
    fetch.add_argument(
        "--series",
        type=str,
        default=None,
        help=(
            "Comma-separated ids: FRED series for --corpus, or RTDSM keys "
            "(real_gdp,payrolls,…) for --rtdsm"
        ),
    )
    fetch.add_argument(
        "--vintage-start",
        type=str,
        default="1990-01-01",
        help="Earliest ALFRED vintage date to request (default: 1990-01-01)",
    )
    fetch.add_argument(
        "--batch-size",
        type=int,
        default=100,
        help="Vintage dates per observations request (default: 100; FRED-limited)",
    )
    fetch.set_defaults(func=_cmd_fetch)
    viewer = sub.add_parser("viewer", help="Launch the interactive as-of scrubber")
    viewer.add_argument("--port", type=int, default=None, help="Streamlit server port")
    viewer.set_defaults(func=_cmd_viewer)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
