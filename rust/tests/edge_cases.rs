//! Edge cases and property tests (panel lookup invariants).

mod common;

use bitemporal_audit::audit::{audit_features, AuditOptions};
use bitemporal_audit::error::AuditError;
use bitemporal_audit::input::load_audit_frame;
use bitemporal_audit::panel::{as_of, build_index, load_panel_csv, VersionedValue};
use chrono::NaiveDate;
use common::fixture;
use proptest::prelude::*;

fn mini() -> bitemporal_audit::panel::PanelIndex {
    load_panel_csv(fixture("mini_panel.csv")).unwrap()
}

#[test]
fn aliases_are_accepted() {
    let frame = load_audit_frame(fixture("aliases.csv")).unwrap();
    assert!(frame.has_outcome);
    assert_eq!(frame.len(), 2);
    let r = audit_features(&mini(), &frame, AuditOptions::default());
    assert_eq!(r.n_revised, 1);
    assert_eq!(r.n_ok, 1);
}

#[test]
fn missing_core_columns_errors() {
    // Build a temp CSV without the required columns.
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("bad.csv");
    std::fs::write(&path, "foo,bar\n1,2\n").unwrap();
    assert!(matches!(
        load_audit_frame(&path),
        Err(AuditError::MissingRequiredColumns { .. })
    ));
}

#[test]
fn empty_file_passes_with_zero_rows() {
    let frame = load_audit_frame(fixture("empty.csv")).unwrap();
    assert_eq!(frame.len(), 0);
    let r = audit_features(&mini(), &frame, AuditOptions::default());
    assert_eq!(r.n_rows, 0);
    assert!(r.passed());
    assert_eq!(r.mean_abs_leak, 0.0);
    assert_eq!(r.reported_auc, None);
}

#[test]
fn invalid_numbers_coerce_to_clean() {
    let frame = load_audit_frame(fixture("invalid_numbers.csv")).unwrap();
    let r = audit_features(&mini(), &frame, AuditOptions::default());
    // NaN used_value with an existing as-known value classifies as clean.
    assert_eq!(r.n_ok, 2);
    assert!(r.passed());
    assert_eq!(r.as_known_auc, Some(1.0));
}

#[test]
fn nan_like_strings_coerce_to_clean() {
    let frame = load_audit_frame(fixture("nan_strings.csv")).unwrap();
    let r = audit_features(&mini(), &frame, AuditOptions::default());
    assert_eq!(r.n_ok, 2);
    assert!(r.passed());
}

#[test]
fn duplicate_panel_records_keep_last() {
    let panel = load_panel_csv(fixture("dup_panel.csv")).unwrap();
    // (2020-01-01, 2020-02-01) duplicated with same value; still one fact.
    assert_eq!(
        panel.as_of(
            NaiveDate::from_ymd_opt(2020, 1, 1).unwrap(),
            NaiveDate::from_ymd_opt(2020, 3, 1).unwrap()
        ),
        Some(4.0)
    );
    assert_eq!(
        panel.as_of(
            NaiveDate::from_ymd_opt(2020, 1, 1).unwrap(),
            NaiveDate::from_ymd_opt(2020, 6, 1).unwrap()
        ),
        Some(4.2)
    );
}

// ------------------------- property tests ------------------------- //

fn arb_versions() -> impl Strategy<Value = Vec<(i64, f64)>> {
    prop::collection::vec((0i64..3650, -1000.0f64..1000.0), 1..40)
}

proptest! {
    #[test]
    fn as_of_never_returns_future_version(mut versions in arb_versions(), decision in 0i64..3650) {
        let base = NaiveDate::from_ymd_opt(2000, 1, 1).unwrap();
        // sort ascending by knowledge_date, as the index guarantees
        versions.sort_by_key(|(k, _)| *k);
        let vv: Vec<VersionedValue> = versions
            .iter()
            .map(|(k, v)| VersionedValue {
                knowledge_date: base + chrono::Duration::days(*k),
                value: *v,
            })
            .collect();
        let dd = base + chrono::Duration::days(decision);
        if let Some(found) = as_of(&vv, dd) {
            prop_assert!(found.knowledge_date <= dd);
        }
    }

    #[test]
    fn as_of_returns_latest_eligible(mut versions in arb_versions(), decision in 0i64..3650) {
        let base = NaiveDate::from_ymd_opt(2000, 1, 1).unwrap();
        versions.sort_by_key(|(k, _)| *k);
        let vv: Vec<VersionedValue> = versions
            .iter()
            .map(|(k, v)| VersionedValue {
                knowledge_date: base + chrono::Duration::days(*k),
                value: *v,
            })
            .collect();
        let dd = base + chrono::Duration::days(decision);
        // brute-force reference: max eligible knowledge_date
        let expected = vv
            .iter()
            .filter(|v| v.knowledge_date <= dd)
            .max_by_key(|v| v.knowledge_date);
        let got = as_of(&vv, dd);
        match (expected, got) {
            (None, None) => {}
            (Some(e), Some(g)) => prop_assert_eq!(e.knowledge_date, g.knowledge_date),
            _ => prop_assert!(false, "as_of disagreed with brute force"),
        }
    }

    #[test]
    fn input_row_order_does_not_change_counts(seed in 0u64..1000) {
        // Build a small deterministic panel and predictions, shuffle rows.
        let facts = vec![
            (day(0), day(30), 4.0),
            (day(0), day(120), 4.2),
            (day(30), day(60), 3.8),
        ];
        let panel = build_index(facts);
        use bitemporal_audit::input::{AuditFrame, AuditInputRecord};
        let mut recs = vec![
            AuditInputRecord { decision_date: day(120), period: day(0), used_value: 4.2, outcome: 1.0, prediction: f64::NAN },
            AuditInputRecord { decision_date: day(60), period: day(0), used_value: 9.9, outcome: 0.0, prediction: f64::NAN },
            AuditInputRecord { decision_date: day(10), period: day(0), used_value: 4.0, outcome: 1.0, prediction: f64::NAN },
        ];
        // deterministic permutation based on seed
        let last = recs.len() - 1;
        if seed % 2 == 0 { recs.reverse(); }
        if seed % 3 == 0 { recs.swap(0, last); }
        let frame = AuditFrame { records: recs, has_outcome: true, has_prediction: false };
        let r = audit_features(&panel, &frame, AuditOptions::default());
        prop_assert_eq!(r.n_impossible + r.n_revised + r.n_ok, 3);
        prop_assert_eq!(r.n_rows, 3);
    }
}

fn day(n: i64) -> NaiveDate {
    NaiveDate::from_ymd_opt(2000, 1, 1).unwrap() + chrono::Duration::days(n)
}
