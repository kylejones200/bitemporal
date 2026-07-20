//! Attestation schema + JSON validity parity.

mod common;

use bitemporal_audit::attestation::{attestation_json, build_attestation, AttestationInputs};
use bitemporal_audit::audit::{audit_features, AuditOptions};
use bitemporal_audit::input::load_audit_frame;
use bitemporal_audit::panel::load_panel_csv;
use common::{demo_panel, sample_backtest};

fn sample_attestation_json() -> String {
    let panel = load_panel_csv(demo_panel()).unwrap();
    let frame = load_audit_frame(sample_backtest()).unwrap();
    let opts = AuditOptions {
        threshold: Some(4.8),
        higher_triggers: true,
        tol: 1e-9,
    };
    let r = audit_features(&panel, &frame, opts);
    let panel_path = demo_panel().to_string_lossy().into_owned();
    let sample_path = sample_backtest().to_string_lossy().into_owned();
    let att = build_attestation(
        &r,
        &AttestationInputs {
            input_path: Some(&sample_path),
            panel_source: "demo",
            panel_path: Some(&panel_path),
            panel_n_vintages: Some(panel.n_vintages()),
        },
    );
    attestation_json(&att)
}

#[test]
fn attestation_is_valid_json_and_matches_python_fields() {
    let text = sample_attestation_json();
    let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
    assert_eq!(parsed["schema_version"], "1.0");
    assert_eq!(parsed["as_known_certified"], false);
    assert_eq!(parsed["verdict"], "FAIL");
    assert_eq!(parsed["tool"], "bitemporal-audit");
    assert_eq!(parsed["tool_version"], "0.1.0");
    assert!(parsed["input"]["sha256"].as_str().unwrap().len() == 64);
    assert_eq!(parsed["input"]["n_rows"], 16);
    assert_eq!(parsed["knowledge_time_check"]["impossible_features"], 3);
    assert_eq!(parsed["knowledge_time_check"]["revised_features"], 11);
    assert_eq!(parsed["knowledge_time_check"]["premature_triggers"], 2);
    assert_eq!(parsed["metrics"]["reported_accuracy"], 0.9375);
    assert_eq!(parsed["metrics"]["as_known_accuracy"], 0.8125);
    assert_eq!(parsed["metrics"]["profitable_trades"], 7);
    assert_eq!(parsed["metrics"]["revised_dependent_trades"], 6);
}

#[test]
fn attestation_never_emits_non_finite() {
    let text = sample_attestation_json();
    assert!(!text.contains("NaN"));
    assert!(!text.contains("Infinity"));
    assert!(!text.contains("inf"));
}

#[test]
fn undefined_metrics_serialize_as_null() {
    // No outcome column and no threshold -> accuracy / triggers null.
    let panel = load_panel_csv(demo_panel()).unwrap();
    let frame = load_audit_frame(common::fixture("missing_outcomes.csv")).unwrap();
    let r = audit_features(&panel, &frame, AuditOptions::default());
    let att = build_attestation(
        &r,
        &AttestationInputs {
            input_path: None,
            panel_source: "demo",
            panel_path: None,
            panel_n_vintages: Some(panel.n_vintages()),
        },
    );
    let parsed: serde_json::Value = serde_json::from_str(&attestation_json(&att)).unwrap();
    assert!(parsed["metrics"]["reported_auc"].is_null());
    assert!(parsed["metrics"]["reported_accuracy"].is_null());
    assert!(parsed["knowledge_time_check"]["premature_triggers"].is_null());
    assert!(parsed["input"]["path"].is_null());
}
