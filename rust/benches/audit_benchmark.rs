//! Criterion micro-benchmarks for panel indexing and the audit loop.
//!
//! Larger end-to-end benchmarks (100k / 1M predictions with wall-clock and
//! peak-memory comparison against Python) live in
//! `scripts/bench_python_rust.py` and `docs/rust-port/benchmark.md`.

use bitemporal_audit::audit::{audit_features, AuditOptions};
use bitemporal_audit::input::{AuditFrame, AuditInputRecord};
use bitemporal_audit::panel::{build_index, PanelIndex};
use chrono::NaiveDate;
use criterion::{criterion_group, criterion_main, Criterion};

fn day(n: i64) -> NaiveDate {
    NaiveDate::from_ymd_opt(2000, 1, 1).unwrap() + chrono::Duration::days(n)
}

fn make_panel(n_periods: usize, n_vintages: usize) -> PanelIndex {
    let mut facts = Vec::with_capacity(n_periods * n_vintages);
    for p in 0..n_periods {
        for v in 0..n_vintages {
            facts.push((
                day(p as i64),
                day((p + v) as i64 + 1),
                (p as f64) + 0.1 * v as f64,
            ));
        }
    }
    build_index(facts)
}

fn make_frame(n_rows: usize, n_periods: usize) -> AuditFrame {
    let mut records = Vec::with_capacity(n_rows);
    for i in 0..n_rows {
        let p = i % n_periods;
        records.push(AuditInputRecord {
            decision_date: day((p + 3) as i64),
            period: day(p as i64),
            used_value: (p as f64) + 0.05,
            outcome: (i % 2) as f64,
            prediction: f64::NAN,
        });
    }
    AuditFrame {
        records,
        has_outcome: true,
        has_prediction: false,
    }
}

fn bench_audit(c: &mut Criterion) {
    let panel = make_panel(10_000, 5);
    let frame = make_frame(100_000, 10_000);
    let opts = AuditOptions {
        threshold: Some(5000.0),
        higher_triggers: true,
        tol: 1e-9,
    };
    c.bench_function("audit_100k", |b| {
        b.iter(|| audit_features(&panel, &frame, opts))
    });
}

fn bench_index(c: &mut Criterion) {
    c.bench_function("build_index_50k_facts", |b| {
        b.iter(|| make_panel(10_000, 5))
    });
}

criterion_group!(benches, bench_audit, bench_index);
criterion_main!(benches);
