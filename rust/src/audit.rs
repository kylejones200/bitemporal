//! The leak auditor: as-of reconstruction, classification, and metric deltas.
//!
//! Mirrors `audit_features` in `src/bitemporal/audit.py` exactly.

use chrono::NaiveDate;

use crate::input::{AuditFrame, AuditInputRecord};
use crate::metrics::{auc, neumaier_sum, round_half_even, values_equal};
use crate::panel::PanelIndex;
use crate::verdict::Verdict;

/// Knowledge-time classification of one audited row.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KnowledgeStatus {
    /// Value existed at decision time and matched within tolerance.
    Clean,
    /// Value existed but was later restated (used the future value).
    Revised,
    /// Value did not exist yet at decision time.
    Impossible,
}

impl KnowledgeStatus {
    pub fn as_str(&self) -> &'static str {
        match self {
            KnowledgeStatus::Clean => "ok",
            KnowledgeStatus::Revised => "revised",
            KnowledgeStatus::Impossible => "impossible",
        }
    }
}

/// One row after audit: the input, the reconstructed as-known value, its status,
/// and the (rounded) leak.
#[derive(Debug, Clone)]
pub struct AuditedRecord {
    pub input: AuditInputRecord,
    pub as_known_value: Option<f64>,
    pub status: KnowledgeStatus,
    pub leak: Option<f64>,
}

/// Full audit result, mirroring the Python `AuditResult` dataclass fields.
#[derive(Debug, Clone)]
pub struct AuditResult {
    pub n_rows: usize,
    pub n_impossible: usize,
    pub n_revised: usize,
    pub n_ok: usize,
    pub mean_abs_leak: f64,
    pub max_abs_leak: f64,
    pub reported_auc: Option<f64>,
    pub as_known_auc: Option<f64>,
    pub reported_accuracy: Option<f64>,
    pub as_known_accuracy: Option<f64>,
    pub threshold: Option<f64>,
    pub reported_triggers: Option<usize>,
    pub as_known_triggers: Option<usize>,
    pub premature_triggers: Option<usize>,
    pub profitable_trades: Option<usize>,
    pub revised_dependent_trades: Option<usize>,
    pub detail: Vec<AuditedRecord>,
}

impl AuditResult {
    /// PASS iff no impossible and no revised features.
    pub fn passed(&self) -> bool {
        self.n_impossible == 0 && self.n_revised == 0
    }

    pub fn verdict(&self) -> Verdict {
        Verdict::from_passed(self.passed())
    }

    /// `reported_auc - as_known_auc`, or `None` if either is undefined.
    pub fn auc_delta(&self) -> Option<f64> {
        match (self.reported_auc, self.as_known_auc) {
            (Some(r), Some(a)) => Some(r - a),
            _ => None,
        }
    }
}

/// Options controlling the audit.
#[derive(Debug, Clone, Copy)]
pub struct AuditOptions {
    pub threshold: Option<f64>,
    pub higher_triggers: bool,
    pub tol: f64,
}

impl Default for AuditOptions {
    fn default() -> Self {
        AuditOptions {
            threshold: None,
            higher_triggers: true,
            tol: crate::metrics::DEFAULT_TOL,
        }
    }
}

fn fires(v: f64, threshold: f64, higher: bool) -> Option<bool> {
    if v.is_nan() {
        return None;
    }
    Some(if higher {
        v >= threshold
    } else {
        v <= threshold
    })
}

/// Reconstruct as-known values and score the leak.
pub fn audit_features(panel: &PanelIndex, frame: &AuditFrame, opts: AuditOptions) -> AuditResult {
    let tol = opts.tol;

    // --- as-of reconstruction + classification -------------------------- //
    let mut detail: Vec<AuditedRecord> = Vec::with_capacity(frame.len());
    for rec in &frame.records {
        let as_known = as_of_lookup(panel, rec.period, rec.decision_date);
        let status = match as_known {
            None => KnowledgeStatus::Impossible,
            Some(ak) => {
                if values_equal(rec.used_value, ak, tol) {
                    KnowledgeStatus::Clean
                } else {
                    KnowledgeStatus::Revised
                }
            }
        };
        let leak = as_known.map(|ak| round_half_even(rec.used_value - ak, 6));
        detail.push(AuditedRecord {
            input: rec.clone(),
            as_known_value: as_known,
            status,
            leak,
        });
    }

    // --- leak statistics (row order preserved for f64 determinism) ------ //
    // Collect |leak| for known rows, in row order, then use compensated
    // summation to match Python's `sum()`.
    let abs_leaks: Vec<f64> = detail
        .iter()
        .filter_map(|d| d.leak)
        .filter(|l| l.is_finite())
        .map(|l| l.abs())
        .collect();
    let mean_abs_leak = if abs_leaks.is_empty() {
        0.0
    } else {
        neumaier_sum(abs_leaks.iter().copied()) / abs_leaks.len() as f64
    };
    let max_abs_leak = abs_leaks
        .iter()
        .copied()
        .fold(0.0f64, |m, x| if x > m { x } else { m });

    let n_impossible = detail
        .iter()
        .filter(|d| d.status == KnowledgeStatus::Impossible)
        .count();
    let n_revised = detail
        .iter()
        .filter(|d| d.status == KnowledgeStatus::Revised)
        .count();
    let n_ok = detail
        .iter()
        .filter(|d| d.status == KnowledgeStatus::Clean)
        .count();

    let mut result = AuditResult {
        n_rows: frame.len(),
        n_impossible,
        n_revised,
        n_ok,
        mean_abs_leak,
        max_abs_leak,
        reported_auc: None,
        as_known_auc: None,
        reported_accuracy: None,
        as_known_accuracy: None,
        threshold: None,
        reported_triggers: None,
        as_known_triggers: None,
        premature_triggers: None,
        profitable_trades: None,
        revised_dependent_trades: None,
        detail,
    };

    // --- metric delta (AUC) --------------------------------------------- //
    if frame.has_outcome {
        let labels: Vec<f64> = result.detail.iter().map(|d| d.input.outcome).collect();
        let (reported_scores, as_known_scores): (Vec<f64>, Vec<f64>) = if frame.has_prediction {
            let p: Vec<f64> = result.detail.iter().map(|d| d.input.prediction).collect();
            (p.clone(), p)
        } else {
            let rep: Vec<f64> = result.detail.iter().map(|d| d.input.used_value).collect();
            let akn: Vec<f64> = result
                .detail
                .iter()
                .map(|d| d.as_known_value.unwrap_or(f64::NAN))
                .collect();
            (rep, akn)
        };
        result.reported_auc = auc(&reported_scores, &labels);
        result.as_known_auc = auc(&as_known_scores, &labels);
    }

    // --- trigger / decision analysis ------------------------------------ //
    if let Some(threshold) = opts.threshold {
        let higher = opts.higher_triggers;
        let reported_fire: Vec<bool> = result
            .detail
            .iter()
            .map(|d| fires(d.input.used_value, threshold, higher).unwrap_or(false))
            .collect();
        let as_known_fire: Vec<Option<bool>> = result
            .detail
            .iter()
            .map(|d| match d.as_known_value {
                Some(v) => fires(v, threshold, higher),
                None => None,
            })
            .collect();

        result.threshold = Some(threshold);
        result.reported_triggers = Some(reported_fire.iter().filter(|&&f| f).count());
        result.as_known_triggers = Some(as_known_fire.iter().filter(|f| **f == Some(true)).count());
        result.premature_triggers = Some(
            reported_fire
                .iter()
                .zip(result.detail.iter())
                .filter(|(rep, d)| **rep && d.as_known_value.is_none())
                .count(),
        );

        if frame.has_outcome {
            let labels: Vec<f64> = result.detail.iter().map(|d| d.input.outcome).collect();

            // reported accuracy
            let mut rep_correct = 0usize;
            let mut n_lab = 0usize;
            for (f, y) in reported_fire.iter().zip(labels.iter()) {
                if y.is_nan() {
                    continue;
                }
                n_lab += 1;
                if bool_to_int(*f) == float_to_int(*y) {
                    rep_correct += 1;
                }
            }
            result.reported_accuracy = if n_lab > 0 {
                Some(rep_correct as f64 / n_lab as f64)
            } else {
                None
            };

            // as-known accuracy
            let mut ak_correct = 0usize;
            let mut ak_n = 0usize;
            for (f, y) in as_known_fire.iter().zip(labels.iter()) {
                if y.is_nan() {
                    continue;
                }
                let decision = f.unwrap_or(false); // can't act -> no trigger
                ak_n += 1;
                if bool_to_int(decision) == float_to_int(*y) {
                    ak_correct += 1;
                }
            }
            result.as_known_accuracy = if ak_n > 0 {
                Some(ak_correct as f64 / ak_n as f64)
            } else {
                None
            };

            // profitable trades & revision dependence
            let mut profitable = 0usize;
            let mut revised_dep = 0usize;
            for (fired, d) in reported_fire.iter().zip(result.detail.iter()) {
                let y = d.input.outcome;
                if *fired && !y.is_nan() && float_to_int(y) == 1 {
                    profitable += 1;
                    if matches!(
                        d.status,
                        KnowledgeStatus::Revised | KnowledgeStatus::Impossible
                    ) {
                        revised_dep += 1;
                    }
                }
            }
            result.profitable_trades = Some(profitable);
            result.revised_dependent_trades = Some(revised_dep);
        }
    }

    result
}

fn bool_to_int(b: bool) -> i64 {
    if b {
        1
    } else {
        0
    }
}

/// Mirror Python `int(float)` truncation toward zero.
fn float_to_int(x: f64) -> i64 {
    x.trunc() as i64
}

fn as_of_lookup(panel: &PanelIndex, period: NaiveDate, decision_date: NaiveDate) -> Option<f64> {
    panel.as_of(period, decision_date)
}

/// Percentage helper mirroring Python `_pct(n, d)`:
/// `None` if `d` is 0; `0.0` if `d` truthy but `n` is 0; else `100*n/d`.
pub fn pct(n: usize, d: usize) -> Option<f64> {
    if n == 0 || d == 0 {
        if d != 0 {
            Some(0.0)
        } else {
            None
        }
    } else {
        Some(100.0 * n as f64 / d as f64)
    }
}
