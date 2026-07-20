//! Audit input (predictions/features) loading and normalization.
//!
//! Mirrors `load_audit_frame` / `normalize_audit_frame` in
//! `src/bitemporal/audit.py`.

use std::path::Path;

use chrono::NaiveDate;

use crate::aliases::{
    header_map, pick, DECISION_ALIASES, OUTCOME_ALIASES, PERIOD_ALIASES, PRED_ALIASES,
    VALUE_ALIASES,
};
use crate::dates::parse_date;
use crate::error::{AuditError, Result};

/// One normalized audit row. `used_value`, `outcome`, and `prediction` use
/// `NaN` to represent a missing / unparseable numeric cell (pandas
/// `to_numeric(errors="coerce")`). `outcome`/`prediction` are only meaningful
/// when the corresponding frame-level flag is set.
#[derive(Debug, Clone)]
pub struct AuditInputRecord {
    pub decision_date: NaiveDate,
    pub period: NaiveDate,
    pub used_value: f64,
    pub outcome: f64,
    pub prediction: f64,
}

/// A normalized audit frame plus which optional columns were present.
#[derive(Debug, Clone)]
pub struct AuditFrame {
    pub records: Vec<AuditInputRecord>,
    pub has_outcome: bool,
    pub has_prediction: bool,
}

impl AuditFrame {
    pub fn len(&self) -> usize {
        self.records.len()
    }

    pub fn is_empty(&self) -> bool {
        self.records.is_empty()
    }
}

/// Coerce a raw cell to f64, mirroring `pd.to_numeric(errors="coerce")`:
/// unparseable values (and empty cells) become `NaN`. Rust natively parses
/// `nan`, `inf`, `-inf`.
pub fn parse_numeric(raw: &str) -> f64 {
    let s = raw.trim();
    if s.is_empty() {
        return f64::NAN;
    }
    s.parse::<f64>().unwrap_or(f64::NAN)
}

/// Read and normalize an audit CSV from a path (streaming).
pub fn load_audit_frame<P: AsRef<Path>>(path: P) -> Result<AuditFrame> {
    let mut rdr = csv::ReaderBuilder::new()
        .flexible(false)
        .from_path(path.as_ref())?;
    let headers: Vec<String> = rdr.headers()?.iter().map(|s| s.to_string()).collect();
    normalize_reader(&mut rdr, &headers)
}

/// Normalize from any CSV reader given already-read headers. Streams rows.
fn normalize_reader<R: std::io::Read>(
    rdr: &mut csv::Reader<R>,
    headers: &[String],
) -> Result<AuditFrame> {
    let map = header_map(headers);
    let decision = pick(&map, DECISION_ALIASES);
    let period = pick(&map, PERIOD_ALIASES);
    let value = pick(&map, VALUE_ALIASES);

    let (decision, period, value) = match (decision, period, value) {
        (Some(d), Some(p), Some(v)) => (d, p, v),
        _ => {
            return Err(AuditError::MissingRequiredColumns {
                got: headers.to_vec(),
            })
        }
    };

    let outcome = pick(&map, OUTCOME_ALIASES);
    let prediction = pick(&map, PRED_ALIASES);
    let has_outcome = outcome.is_some();
    let has_prediction = prediction.is_some();

    let mut records = Vec::new();
    let mut record = csv::StringRecord::new();
    while rdr.read_record(&mut record)? {
        let get = |idx: usize| record.get(idx).unwrap_or("");
        let decision_date = parse_date("decision_date", get(decision))?;
        let period_date = parse_date("period", get(period))?;
        let used_value = parse_numeric(get(value));
        let outcome_val = match outcome {
            Some(i) => parse_numeric(get(i)),
            None => f64::NAN,
        };
        let prediction_val = match prediction {
            Some(i) => parse_numeric(get(i)),
            None => f64::NAN,
        };
        records.push(AuditInputRecord {
            decision_date,
            period: period_date,
            used_value,
            outcome: outcome_val,
            prediction: prediction_val,
        });
    }

    Ok(AuditFrame {
        records,
        has_outcome,
        has_prediction,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use tempfile::NamedTempFile;

    fn write_csv(contents: &str) -> NamedTempFile {
        let mut f = NamedTempFile::new().unwrap();
        f.write_all(contents.as_bytes()).unwrap();
        f
    }

    #[test]
    fn normalizes_aliases() {
        let f = write_csv("asof,obs_date,feature_value,label\n2018-06-01,2017-09-01,4.3,1\n");
        let frame = load_audit_frame(f.path()).unwrap();
        assert_eq!(frame.len(), 1);
        assert!(frame.has_outcome);
        assert!(!frame.has_prediction);
        let r = &frame.records[0];
        assert_eq!(r.used_value, 4.3);
        assert_eq!(r.outcome, 1.0);
    }

    #[test]
    fn requires_core_columns() {
        let f = write_csv("foo,bar\n1,2\n");
        assert!(matches!(
            load_audit_frame(f.path()),
            Err(AuditError::MissingRequiredColumns { .. })
        ));
    }

    #[test]
    fn coerces_bad_numbers_to_nan() {
        let f = write_csv("decision_date,period,used_value\n2018-06-01,2017-09-01,N/A\n");
        let frame = load_audit_frame(f.path()).unwrap();
        assert!(frame.records[0].used_value.is_nan());
    }

    #[test]
    fn bad_date_is_error() {
        let f = write_csv("decision_date,period,used_value\nnope,2017-09-01,4.3\n");
        assert!(matches!(
            load_audit_frame(f.path()),
            Err(AuditError::BadDate { .. })
        ));
    }
}
