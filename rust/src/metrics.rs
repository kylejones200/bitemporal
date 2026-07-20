//! Floating-point helpers and the dependency-free AUC implementation.
//!
//! Mirrors `_auc` in `src/bitemporal/audit.py` (Mann-Whitney U, ties averaged),
//! plus the comparison / rounding rules from the behavioral contract.

use std::collections::HashMap;

/// Absolute tolerance for revision detection (matches Python `tol = 1e-9`).
pub const DEFAULT_TOL: f64 = 1e-9;

/// Values are "equal" (clean, not revised) unless they differ by more than
/// `tol`. Defined as `!(|a-b| > tol)` so that a `NaN` operand yields `true`
/// (clean) — exactly matching Python's `abs(uv-ak) > tol` revised test. The
/// negated comparison is deliberate (it preserves the NaN branch), so the
/// partial-ord lint is suppressed here.
#[allow(clippy::neg_cmp_op_on_partial_ord)]
pub fn values_equal(a: f64, b: f64, tol: f64) -> bool {
    !((a - b).abs() > tol)
}

/// Normalize negative zero to positive zero for presentation/serialization.
pub fn normalize_zero(x: f64) -> f64 {
    if x == 0.0 {
        0.0
    } else {
        x
    }
}

/// Round to `digits` decimal places using round-half-to-even, matching Python's
/// built-in `round(x, digits)`. Non-finite inputs pass through unchanged.
pub fn round_half_even(x: f64, digits: usize) -> f64 {
    if !x.is_finite() {
        return x;
    }
    // Rust's float formatting rounds half-to-even, matching Python `round`.
    format!("{x:.digits$}").parse().unwrap_or(x)
}

/// Turn a possibly-non-finite metric into an optional finite value for JSON
/// (`NaN`/`Infinity` -> `None` -> `null`; `-0.0` -> `0.0`).
pub fn finite_or_none(x: f64) -> Option<f64> {
    if x.is_finite() {
        Some(normalize_zero(x))
    } else {
        None
    }
}

fn norm_bits(x: f64) -> u64 {
    normalize_zero(x).to_bits()
}

/// Compensated (Neumaier / improved Kahan-Babuska) summation, matching the
/// algorithm CPython's built-in `sum()` uses for floats since Python 3.12.
/// A naive left fold would differ by up to 1 ULP from Python, breaking exact
/// attestation parity, so this is used everywhere Python calls `sum()`.
pub fn neumaier_sum<I: IntoIterator<Item = f64>>(values: I) -> f64 {
    let mut sum = 0.0f64;
    let mut c = 0.0f64;
    for x in values {
        let t = sum + x;
        if sum.abs() >= x.abs() {
            c += (sum - t) + x;
        } else {
            c += (x - t) + sum;
        }
        sum = t;
    }
    sum + c
}

/// Dependency-free ROC AUC via the Mann-Whitney U statistic (ties averaged).
///
/// `scores` and `labels` are parallel; a `NaN` in either position drops that
/// pair (mirroring Python's `s is not None and not isna(s) and not isna(l)`).
/// Returns `None` when either class is empty.
pub fn auc(scores: &[f64], labels: &[f64]) -> Option<f64> {
    let pairs: Vec<(f64, f64)> = scores
        .iter()
        .zip(labels.iter())
        .filter(|(s, l)| !s.is_nan() && !l.is_nan())
        .map(|(s, l)| (*s, *l))
        .collect();

    let n_pos = pairs.iter().filter(|(_, l)| *l == 1.0).count();
    let n_neg = pairs.iter().filter(|(_, l)| *l == 0.0).count();
    if n_pos == 0 || n_neg == 0 {
        return None;
    }

    let mut ordered: Vec<f64> = pairs.iter().map(|(s, _)| *s).collect();
    ordered.sort_by(|a, b| a.partial_cmp(b).expect("finite scores are comparable"));

    // Average ranks (1-indexed) for tied score values.
    let mut ranks: HashMap<u64, f64> = HashMap::new();
    let mut i = 0usize;
    while i < ordered.len() {
        let mut j = i;
        while j + 1 < ordered.len() && ordered[j + 1] == ordered[i] {
            j += 1;
        }
        let avg_rank = ((i + 1) + (j + 1)) as f64 / 2.0;
        ranks.insert(norm_bits(ordered[i]), avg_rank);
        i = j + 1;
    }

    // Sum ranks of positive-class scores, in pairs order (matches Python's
    // compensated `sum()`).
    let rank_sum_pos: f64 = neumaier_sum(
        pairs
            .iter()
            .filter(|(_, l)| *l == 1.0)
            .map(|(s, _)| ranks[&norm_bits(*s)]),
    );

    let auc = (rank_sum_pos - (n_pos * (n_pos + 1)) as f64 / 2.0) / (n_pos * n_neg) as f64;
    Some(auc)
}

#[cfg(test)]
mod tests {
    use super::*;
    use approx::assert_relative_eq;

    #[test]
    fn values_equal_treats_nan_as_clean() {
        assert!(values_equal(f64::NAN, 4.0, 1e-9));
        assert!(values_equal(4.0, 4.0, 1e-9));
        assert!(!values_equal(4.0, 4.1, 1e-9));
    }

    #[test]
    fn round_matches_python_half_even() {
        assert_eq!(round_half_even(0.0999999999999996, 6), 0.1);
        assert_eq!(round_half_even(2.5, 0), 2.0);
        assert_eq!(round_half_even(3.5, 0), 4.0);
    }

    #[test]
    fn auc_none_for_single_class() {
        assert_eq!(auc(&[0.1, 0.2, 0.3], &[1.0, 1.0, 1.0]), None);
        assert_eq!(auc(&[0.1, 0.2, 0.3], &[0.0, 0.0, 0.0]), None);
        assert_eq!(auc(&[], &[]), None);
    }

    #[test]
    fn auc_perfect_separation() {
        let a = auc(&[0.1, 0.2, 0.9, 0.95], &[0.0, 0.0, 1.0, 1.0]).unwrap();
        assert_relative_eq!(a, 1.0, epsilon = 1e-12);
    }

    #[test]
    fn auc_all_tied_is_half() {
        let a = auc(&[0.5, 0.5, 0.5, 0.5], &[1.0, 0.0, 1.0, 0.0]).unwrap();
        assert_relative_eq!(a, 0.5, epsilon = 1e-12);
    }
}
