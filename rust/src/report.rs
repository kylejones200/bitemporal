//! Human-readable report, byte-for-byte matching Python `format_report`.

use crate::audit::{pct, AuditResult};

const RULE: &str = "============================================================";

/// Group an integer with thousands separators (matches Python `{:,}`).
fn commas(n: usize) -> String {
    let s = n.to_string();
    let bytes = s.as_bytes();
    let mut out = String::with_capacity(s.len() + s.len() / 3);
    let len = bytes.len();
    for (i, b) in bytes.iter().enumerate() {
        if i > 0 && (len - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(*b as char);
    }
    out
}

/// Format `value` (a fraction) as a percentage with 2 decimals (`{:.2%}`).
fn pct2(value: f64) -> String {
    format!("{:.2}%", value * 100.0)
}

/// Render the audit report exactly as Python's `format_report`.
pub fn format_report(r: &AuditResult, panel_label: &str) -> String {
    let mut lines: Vec<String> = Vec::new();
    lines.push(RULE.to_string());
    lines.push("  BITEMPORAL LEAK AUDIT".to_string());
    if !panel_label.is_empty() {
        lines.push(format!("  panel: {panel_label}"));
    }
    lines.push(RULE.to_string());
    lines.push(String::new());

    let leak_rows = r.n_impossible + r.n_revised;
    lines.push(format!(
        "Your backtest used {} values that were unavailable or revised after prediction time.",
        commas(leak_rows)
    ));
    lines.push(format!("  rows audited          {}", commas(r.n_rows)));
    lines.push(format!(
        "  impossible features   {}  (not yet published)",
        commas(r.n_impossible)
    ));
    lines.push(format!(
        "  revised features      {}  (used the future value)",
        commas(r.n_revised)
    ));
    lines.push(format!("  clean                 {}", commas(r.n_ok)));
    if r.max_abs_leak != 0.0 {
        lines.push(format!("  mean |leak|           {:.4}", r.mean_abs_leak));
        lines.push(format!("  max  |leak|           {:.4}", r.max_abs_leak));
    }
    lines.push(String::new());

    if r.reported_auc.is_some() || r.as_known_auc.is_some() {
        let rep = match r.reported_auc {
            None => "n/a".to_string(),
            Some(v) => format!("{v:.2}"),
        };
        let akn = match r.as_known_auc {
            None => "n/a".to_string(),
            Some(v) => format!("{v:.2}"),
        };
        lines.push(format!("Reported AUC:  {rep}"));
        lines.push(format!("As-known AUC:  {akn}"));
        if let Some(delta) = r.auc_delta() {
            lines.push(format!("  overstated by {delta:+.2} AUC"));
        }
        lines.push(String::new());
    }

    if let Some(acc) = r.reported_accuracy {
        lines.push(format!("Reported accuracy:  {}", pct2(acc)));
        if let Some(ak) = r.as_known_accuracy {
            lines.push(format!("As-known accuracy:  {}", pct2(ak)));
        }
        lines.push(String::new());
    }

    let profitable = r.profitable_trades.unwrap_or(0);
    if profitable != 0 {
        let revised_dep = r.revised_dependent_trades.unwrap_or(0);
        let share = pct(revised_dep, profitable).unwrap_or(0.0);
        lines.push(format!(
            "{share:.0}% of profitable decisions depended on revised or unavailable data ({revised_dep}/{profitable})."
        ));
    }
    if let Some(prem) = r.premature_triggers {
        lines.push(format!(
            "{prem} triggers fired before the underlying data was published."
        ));
    }
    if profitable != 0 || r.premature_triggers.is_some() {
        lines.push(String::new());
    }

    lines.push(format!("VERDICT: {}", r.verdict().as_phrase()));
    lines.push(RULE.to_string());
    lines.join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn commas_groups_thousands() {
        assert_eq!(commas(16), "16");
        assert_eq!(commas(1000), "1,000");
        assert_eq!(commas(1000000), "1,000,000");
        assert_eq!(commas(12345), "12,345");
    }

    #[test]
    fn pct2_matches_python() {
        assert_eq!(pct2(0.9375), "93.75%");
        assert_eq!(pct2(0.8125), "81.25%");
    }
}
