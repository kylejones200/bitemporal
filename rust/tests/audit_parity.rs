//! Audit-semantics parity against the Python oracle values.

mod common;

use approx::assert_relative_eq;
use bitemporal_audit::audit::{audit_features, pct, AuditOptions};
use bitemporal_audit::input::load_audit_frame;
use bitemporal_audit::panel::{load_panel_csv, PanelIndex};
use common::{demo_panel, fixture, sample_backtest};

fn mini() -> PanelIndex {
    load_panel_csv(fixture("mini_panel.csv")).unwrap()
}

fn audit_mini(name: &str, opts: AuditOptions) -> bitemporal_audit::audit::AuditResult {
    let panel = mini();
    let frame = load_audit_frame(fixture(name)).unwrap();
    audit_features(&panel, &frame, opts)
}

#[test]
fn sample_flags_revised_and_impossible() {
    let panel = load_panel_csv(demo_panel()).unwrap();
    let frame = load_audit_frame(sample_backtest()).unwrap();
    let opts = AuditOptions {
        threshold: Some(4.8),
        higher_triggers: true,
        tol: 1e-9,
    };
    let r = audit_features(&panel, &frame, opts);

    assert_eq!(r.n_rows, 16);
    assert_eq!(r.n_impossible, 3);
    assert_eq!(r.n_revised, 11);
    assert_eq!(r.n_ok, 2);
    assert!(!r.passed());
    assert_eq!(r.premature_triggers, Some(2));
    assert!(r.revised_dependent_trades.unwrap() <= r.profitable_trades.unwrap());
    assert_eq!(r.profitable_trades, Some(7));
    assert_eq!(r.revised_dependent_trades, Some(6));

    // Exact float parity with Python.
    assert_eq!(r.mean_abs_leak, 0.08461538461538462);
    assert_relative_eq!(r.max_abs_leak, 0.1, epsilon = 1e-12);
    assert_eq!(r.reported_accuracy, Some(0.9375));
    assert_eq!(r.as_known_accuracy, Some(0.8125));
    assert_eq!(r.reported_auc, Some(0.9920634920634921));
    assert_eq!(r.as_known_auc, Some(1.0));
}

#[test]
fn clean_table_passes() {
    let panel = load_panel_csv(demo_panel()).unwrap();
    let frame = load_audit_frame(fixture("clean.csv")).unwrap();
    let r = audit_features(&panel, &frame, AuditOptions::default());
    assert_eq!(r.n_impossible, 0);
    assert_eq!(r.n_revised, 0);
    assert!(r.passed());
}

#[test]
fn mixed_counts_match_python() {
    let r = audit_mini("mixed.csv", AuditOptions::default());
    assert_eq!(r.n_rows, 3);
    assert_eq!(r.n_impossible, 1);
    assert_eq!(r.n_revised, 1);
    assert_eq!(r.n_ok, 1);
    assert!(!r.passed());
    assert_eq!(r.reported_auc, Some(0.0));
    assert_eq!(r.as_known_auc, Some(1.0));
}

#[test]
fn revised_only_is_fail() {
    let r = audit_mini("revised_only.csv", AuditOptions::default());
    assert_eq!(r.n_revised, 2);
    assert_eq!(r.n_impossible, 0);
    assert!(!r.passed());
    assert_eq!(r.reported_auc, Some(0.5));
    assert_eq!(r.as_known_auc, Some(1.0));
}

#[test]
fn impossible_only_is_fail() {
    let r = audit_mini("impossible_only.csv", AuditOptions::default());
    assert_eq!(r.n_impossible, 2);
    assert_eq!(r.n_revised, 0);
    assert!(!r.passed());
}

#[test]
fn single_class_auc_none() {
    let r = audit_mini("single_class.csv", AuditOptions::default());
    assert_eq!(r.reported_auc, None);
    assert_eq!(r.as_known_auc, None);
    assert!(r.passed());
}

#[test]
fn tied_scores_auc_half() {
    let r = audit_mini("tied_scores.csv", AuditOptions::default());
    assert_eq!(r.reported_auc, Some(0.5));
    assert_eq!(r.as_known_auc, Some(0.5));
    assert!(r.passed());
}

#[test]
fn missing_panel_periods_impossible() {
    let r = audit_mini("missing_panel_periods.csv", AuditOptions::default());
    assert_eq!(r.n_impossible, 2);
    assert!(!r.passed());
}

#[test]
fn pct_helper_matches_python() {
    assert_eq!(pct(6, 7), Some(600.0 / 7.0));
    assert_eq!(pct(0, 5), Some(0.0));
    assert_eq!(pct(3, 0), None);
    assert_eq!(pct(0, 0), None);
}

#[test]
fn reordering_predictions_preserves_counts() {
    let panel = load_panel_csv(demo_panel()).unwrap();
    let mut frame = load_audit_frame(sample_backtest()).unwrap();
    let opts = AuditOptions {
        threshold: Some(4.8),
        higher_triggers: true,
        tol: 1e-9,
    };
    let base = audit_features(&panel, &frame, opts);
    frame.records.reverse();
    let rev = audit_features(&panel, &frame, opts);
    assert_eq!(base.n_impossible, rev.n_impossible);
    assert_eq!(base.n_revised, rev.n_revised);
    assert_eq!(base.n_ok, rev.n_ok);
    assert_eq!(base.premature_triggers, rev.premature_triggers);
    assert_eq!(base.profitable_trades, rev.profitable_trades);
}
