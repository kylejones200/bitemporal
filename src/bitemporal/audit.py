"""
audit.py
========
The leak auditor: knowledge-time assurance for backtests and feature tables.

Point it at a predictions/features table and a bitemporal panel. It
reconstructs what was knowable on each historical ``decision_date`` and reports:

  - impossible features   (values that did not exist yet at decision time)
  - revised features      (values later restated -- the backtest used the future)
  - premature triggers    (a rule fired before the underlying data was published)
  - metric delta          (reported vs as-known AUC / accuracy)
  - revised-dependent PnL  (share of "profitable" decisions leaning on revisions)

It also emits a machine-verifiable attestation stub -- the seed of an
"As-Known Certified" record proving an analysis used no future information.

Input schema (CSV or DataFrame), flexible column names:
    decision_date   when the decision/prediction was made        (required)
    period          the valid-time period the feature refers to  (required)
    used_value      the value the pipeline actually used          (required)
                    aliases: value, feature_value, feature
    outcome         realized label for metric scoring (0/1)       (optional)
    prediction      model score/decision, if not the feature      (optional)
                    aliases: signal, score, pred
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

from bitemporal.series import BitemporalSeries

TOOL_NAME = "bitemporal-audit"
TOOL_VERSION = "0.1.0"

_DECISION_ALIASES = ("decision_date", "decision", "asof", "as_of", "knowledge_date")
_PERIOD_ALIASES = ("period", "obs_date", "valid_date", "date")
_VALUE_ALIASES = ("used_value", "value", "feature_value", "feature")
_OUTCOME_ALIASES = ("outcome", "label", "target", "y")
_PRED_ALIASES = ("prediction", "signal", "score", "pred")


def _pick(cols: dict, aliases: tuple[str, ...]) -> Optional[str]:
    for a in aliases:
        if a in cols:
            return cols[a]
    return None


def load_audit_frame(path: Path | str) -> pd.DataFrame:
    """Read and normalize an audit CSV into canonical columns."""
    raw = pd.read_csv(path)
    return normalize_audit_frame(raw)


def normalize_audit_frame(raw: pd.DataFrame) -> pd.DataFrame:
    cols = {c.lower().strip(): c for c in raw.columns}
    decision = _pick(cols, _DECISION_ALIASES)
    period = _pick(cols, _PERIOD_ALIASES)
    value = _pick(cols, _VALUE_ALIASES)
    if decision is None or period is None or value is None:
        raise ValueError(
            "audit table needs decision_date, period, and used_value columns "
            f"(got {list(raw.columns)})"
        )
    out = pd.DataFrame(
        {
            "decision_date": pd.to_datetime(raw[decision]),
            "period": pd.to_datetime(raw[period]),
            "used_value": pd.to_numeric(raw[value], errors="coerce"),
        }
    )
    outcome = _pick(cols, _OUTCOME_ALIASES)
    if outcome is not None:
        out["outcome"] = pd.to_numeric(raw[outcome], errors="coerce")
    pred = _pick(cols, _PRED_ALIASES)
    if pred is not None:
        out["prediction"] = pd.to_numeric(raw[pred], errors="coerce")
    return out


def _auc(scores: list[float], labels: list[float]) -> Optional[float]:
    """Dependency-free ROC AUC via the Mann-Whitney U statistic (ties averaged)."""
    pairs = [
        (float(s), float(l))
        for s, l in zip(scores, labels)
        if s is not None and not pd.isna(s) and not pd.isna(l)
    ]
    pos = [s for s, l in pairs if l == 1]
    neg = [s for s, l in pairs if l == 0]
    n_pos, n_neg = len(pos), len(neg)
    if n_pos == 0 or n_neg == 0:
        return None
    ordered = sorted((s for s, _ in pairs))
    # average ranks (1-indexed) for tie handling
    ranks: dict[float, float] = {}
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1] == ordered[i]:
            j += 1
        avg_rank = (i + 1 + j + 1) / 2.0
        ranks[ordered[i]] = avg_rank
        i = j + 1
    rank_sum_pos = sum(ranks[s] for s in pos)
    auc = (rank_sum_pos - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)
    return float(auc)


@dataclass
class AuditResult:
    n_rows: int
    n_impossible: int
    n_revised: int
    n_ok: int
    mean_abs_leak: float
    max_abs_leak: float
    reported_auc: Optional[float] = None
    as_known_auc: Optional[float] = None
    reported_accuracy: Optional[float] = None
    as_known_accuracy: Optional[float] = None
    threshold: Optional[float] = None
    reported_triggers: Optional[int] = None
    as_known_triggers: Optional[int] = None
    premature_triggers: Optional[int] = None
    profitable_trades: Optional[int] = None
    revised_dependent_trades: Optional[int] = None
    detail: pd.DataFrame = field(default_factory=pd.DataFrame, repr=False)

    @property
    def passed(self) -> bool:
        return self.n_impossible == 0 and self.n_revised == 0

    @property
    def auc_delta(self) -> Optional[float]:
        if self.reported_auc is None or self.as_known_auc is None:
            return None
        return self.reported_auc - self.as_known_auc


def audit_features(
    series: BitemporalSeries,
    df: pd.DataFrame,
    *,
    threshold: Optional[float] = None,
    higher_triggers: bool = True,
    tol: float = 1e-9,
) -> AuditResult:
    """Reconstruct as-known values and score the leak.

    Parameters
    ----------
    series:
        The bitemporal panel to reconstruct knowledge-time truth from.
    df:
        Normalized audit frame (see ``normalize_audit_frame``).
    threshold:
        If given, turns ``used_value``/as-known value into a binary trigger
        (``value >= threshold`` when ``higher_triggers`` else ``<=``) so the
        auditor can report premature triggers and decision accuracy.
    """
    df = df.copy()
    as_known: list[Optional[float]] = []
    for _, row in df.iterrows():
        as_known.append(series.as_of(row["period"], row["decision_date"]))
    df["as_known_value"] = as_known

    def _status(row) -> str:
        ak = row["as_known_value"]
        if ak is None or pd.isna(ak):
            return "impossible"
        if abs(float(row["used_value"]) - float(ak)) > tol:
            return "revised"
        return "ok"

    df["status"] = df.apply(_status, axis=1)
    df["leak"] = [
        None
        if ak is None or pd.isna(ak)
        else round(float(uv) - float(ak), 6)
        for uv, ak in zip(df["used_value"], df["as_known_value"])
    ]

    abs_leaks = [abs(float(x)) for x in df["leak"] if x is not None and pd.notna(x)]
    n_impossible = int((df["status"] == "impossible").sum())
    n_revised = int((df["status"] == "revised").sum())
    n_ok = int((df["status"] == "ok").sum())

    result = AuditResult(
        n_rows=int(len(df)),
        n_impossible=n_impossible,
        n_revised=n_revised,
        n_ok=n_ok,
        mean_abs_leak=float(sum(abs_leaks) / len(abs_leaks)) if abs_leaks else 0.0,
        max_abs_leak=float(max(abs_leaks)) if abs_leaks else 0.0,
        detail=df,
    )

    # --- metric delta -------------------------------------------------- #
    if "outcome" in df.columns:
        # Score = the model prediction if provided, else the feature value.
        if "prediction" in df.columns:
            reported_scores = df["prediction"].tolist()
            as_known_scores = df["prediction"].tolist()  # prediction is fixed
        else:
            reported_scores = df["used_value"].tolist()
            as_known_scores = [
                None if (ak is None or pd.isna(ak)) else float(ak)
                for ak in df["as_known_value"]
            ]
        labels = df["outcome"].tolist()
        result.reported_auc = _auc(reported_scores, labels)
        result.as_known_auc = _auc(as_known_scores, labels)

    # --- trigger / decision analysis ----------------------------------- #
    if threshold is not None:
        def _fires(v) -> Optional[bool]:
            if v is None or pd.isna(v):
                return None
            return (float(v) >= threshold) if higher_triggers else (float(v) <= threshold)

        reported_fire = [bool(_fires(v)) for v in df["used_value"]]
        as_known_fire = [_fires(v) for v in df["as_known_value"]]

        result.threshold = float(threshold)
        result.reported_triggers = int(sum(reported_fire))
        result.as_known_triggers = int(
            sum(1 for f in as_known_fire if f is True)
        )
        # Premature: reported rule fired, but the value was not yet published.
        result.premature_triggers = int(
            sum(
                1
                for rep, ak in zip(reported_fire, df["as_known_value"])
                if rep and (ak is None or pd.isna(ak))
            )
        )

        if "outcome" in df.columns:
            labels = df["outcome"].tolist()
            rep_correct = sum(
                1 for f, y in zip(reported_fire, labels)
                if not pd.isna(y) and int(f) == int(y)
            )
            n_lab = sum(1 for y in labels if not pd.isna(y))
            result.reported_accuracy = rep_correct / n_lab if n_lab else None

            ak_correct = 0
            ak_n = 0
            for f, y in zip(as_known_fire, labels):
                if pd.isna(y):
                    continue
                decision = bool(f) if f is not None else False  # can't act -> no trigger
                ak_n += 1
                if int(decision) == int(y):
                    ak_correct += 1
            result.as_known_accuracy = ak_correct / ak_n if ak_n else None

            # Profitable trades = fired & outcome == 1; how many leaned on revisions?
            profitable = 0
            revised_dep = 0
            for fired, status, y in zip(
                reported_fire, df["status"], labels
            ):
                if fired and not pd.isna(y) and int(y) == 1:
                    profitable += 1
                    if status in ("revised", "impossible"):
                        revised_dep += 1
            result.profitable_trades = profitable
            result.revised_dependent_trades = revised_dep

    return result


def _pct(n: Optional[int], d: Optional[int]) -> Optional[float]:
    if not n or not d:
        return 0.0 if d else None
    return 100.0 * n / d


def format_report(result: AuditResult, panel_label: str = "") -> str:
    r = result
    lines: list[str] = []
    lines.append("=" * 60)
    lines.append("  BITEMPORAL LEAK AUDIT")
    if panel_label:
        lines.append(f"  panel: {panel_label}")
    lines.append("=" * 60)
    lines.append("")

    leak_rows = r.n_impossible + r.n_revised
    lines.append(
        f"Your backtest used {leak_rows:,} values that were unavailable or "
        f"revised after prediction time."
    )
    lines.append(f"  rows audited          {r.n_rows:,}")
    lines.append(f"  impossible features   {r.n_impossible:,}  (not yet published)")
    lines.append(f"  revised features      {r.n_revised:,}  (used the future value)")
    lines.append(f"  clean                 {r.n_ok:,}")
    if r.max_abs_leak:
        lines.append(f"  mean |leak|           {r.mean_abs_leak:.4f}")
        lines.append(f"  max  |leak|           {r.max_abs_leak:.4f}")
    lines.append("")

    if r.reported_auc is not None or r.as_known_auc is not None:
        rep = "n/a" if r.reported_auc is None else f"{r.reported_auc:.2f}"
        akn = "n/a" if r.as_known_auc is None else f"{r.as_known_auc:.2f}"
        lines.append(f"Reported AUC:  {rep}")
        lines.append(f"As-known AUC:  {akn}")
        if r.auc_delta is not None:
            lines.append(f"  overstated by {r.auc_delta:+.2f} AUC")
        lines.append("")

    if r.reported_accuracy is not None:
        lines.append(f"Reported accuracy:  {r.reported_accuracy:.2%}")
        if r.as_known_accuracy is not None:
            lines.append(f"As-known accuracy:  {r.as_known_accuracy:.2%}")
        lines.append("")

    if r.profitable_trades:
        share = _pct(r.revised_dependent_trades, r.profitable_trades)
        lines.append(
            f"{share:.0f}% of profitable decisions depended on revised or "
            f"unavailable data "
            f"({r.revised_dependent_trades}/{r.profitable_trades})."
        )
    if r.premature_triggers is not None:
        lines.append(
            f"{r.premature_triggers} triggers fired before the underlying data "
            f"was published."
        )
    if r.profitable_trades or r.premature_triggers is not None:
        lines.append("")

    verdict = "PASS — As-Known consistent" if r.passed else "FAIL — used future information"
    lines.append(f"VERDICT: {verdict}")
    lines.append("=" * 60)
    return "\n".join(lines)


def _sha256_file(path: Path) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def build_attestation(
    result: AuditResult,
    *,
    input_path: Optional[Path | str] = None,
    panel_source: str = "",
    panel_path: Optional[Path | str] = None,
    panel_n_vintages: Optional[int] = None,
) -> dict:
    """Machine-verifiable attestation stub — the seed of As-Known Certified."""
    r = result
    input_sha = _sha256_file(Path(input_path)) if input_path else None
    panel_sha = _sha256_file(Path(panel_path)) if panel_path else None

    return {
        "as_known_certified": bool(r.passed),
        "verdict": "PASS" if r.passed else "FAIL",
        "tool": TOOL_NAME,
        "tool_version": TOOL_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "method": "as_of(period, decision_date) reconstruction over bitemporal panel",
        "input": {
            "path": str(input_path) if input_path else None,
            "sha256": input_sha,
            "n_rows": r.n_rows,
        },
        "panel": {
            "source": panel_source,
            "path": str(panel_path) if panel_path else None,
            "sha256": panel_sha,
            "n_vintages": panel_n_vintages,
        },
        "knowledge_time_check": {
            "impossible_features": r.n_impossible,
            "revised_features": r.n_revised,
            "clean_features": r.n_ok,
            "mean_abs_leak": r.mean_abs_leak,
            "max_abs_leak": r.max_abs_leak,
            "premature_triggers": r.premature_triggers,
        },
        "metrics": {
            "reported_auc": r.reported_auc,
            "as_known_auc": r.as_known_auc,
            "auc_delta": r.auc_delta,
            "reported_accuracy": r.reported_accuracy,
            "as_known_accuracy": r.as_known_accuracy,
            "profitable_trades": r.profitable_trades,
            "revised_dependent_trades": r.revised_dependent_trades,
        },
    }


def attestation_json(attestation: dict) -> str:
    return json.dumps(attestation, indent=2, default=str)
