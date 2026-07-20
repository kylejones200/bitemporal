//! Bitemporal panel loading, indexing, and point-in-time `as_of` lookup.
//!
//! Mirrors `series_from_frame` / `BitemporalSeries.as_of` in
//! `src/bitemporal/series.py` and the file-resolution part of
//! `load_unrate_panel` in `src/bitemporal/panel.py`.

use std::collections::HashMap;
use std::path::{Path, PathBuf};

use chrono::NaiveDate;

use crate::aliases::PANEL_VALUE_ALIASES;
use crate::dates::parse_date;
use crate::error::{AuditError, Result};
use crate::input::parse_numeric;

/// One `(knowledge_date, value)` version of an observation period.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct VersionedValue {
    pub knowledge_date: NaiveDate,
    pub value: f64,
}

/// Panel indexed by observation period, each period's versions sorted ascending
/// by `knowledge_date`.
#[derive(Debug, Clone)]
pub struct PanelIndex {
    by_period: HashMap<NaiveDate, Vec<VersionedValue>>,
    n_vintages: usize,
    n_periods: usize,
    n_facts: usize,
}

impl PanelIndex {
    /// Reconstruct the value for `period` as known on `decision_date`.
    ///
    /// Returns `None` if the period is unknown or no vintage was published on or
    /// before the decision date.
    pub fn as_of(&self, period: NaiveDate, decision_date: NaiveDate) -> Option<f64> {
        let versions = self.by_period.get(&period)?;
        as_of(versions, decision_date).map(|v| v.value)
    }

    pub fn n_vintages(&self) -> usize {
        self.n_vintages
    }
    pub fn n_periods(&self) -> usize {
        self.n_periods
    }
    pub fn n_facts(&self) -> usize {
        self.n_facts
    }
}

/// Find the latest version whose `knowledge_date <= decision_date`.
///
/// `versions` must be sorted ascending by `knowledge_date`. Uses binary search;
/// complexity `O(log V)`.
pub fn as_of(versions: &[VersionedValue], decision_date: NaiveDate) -> Option<&VersionedValue> {
    // partition_point returns the count of elements with kd <= decision_date.
    let idx = versions.partition_point(|v| v.knowledge_date <= decision_date);
    if idx == 0 {
        None
    } else {
        Some(&versions[idx - 1])
    }
}

/// Build a panel index from raw (period, vintage_date, value) triples in file
/// order. Rows with a NaN value are dropped. Duplicate `(period, vintage_date)`
/// pairs keep the **last** value seen in file order (stable "keep last").
pub fn build_index(mut facts: Vec<(NaiveDate, NaiveDate, f64)>) -> PanelIndex {
    // Deduplicate on (period, vintage_date), last wins, preserving file order.
    let mut last_index: HashMap<(NaiveDate, NaiveDate), usize> = HashMap::new();
    let mut keep: Vec<bool> = vec![true; facts.len()];
    for (i, (p, vd, val)) in facts.iter().enumerate() {
        if val.is_nan() {
            keep[i] = false;
            continue;
        }
        if let Some(&prev) = last_index.get(&(*p, *vd)) {
            keep[prev] = false;
        }
        last_index.insert((*p, *vd), i);
    }

    let mut by_period: HashMap<NaiveDate, Vec<VersionedValue>> = HashMap::new();
    let mut vintage_set: HashMap<NaiveDate, ()> = HashMap::new();
    let mut n_facts = 0usize;
    for (i, (p, vd, val)) in facts.drain(..).enumerate() {
        if !keep[i] {
            continue;
        }
        by_period.entry(p).or_default().push(VersionedValue {
            knowledge_date: vd,
            value: val,
        });
        vintage_set.insert(vd, ());
        n_facts += 1;
    }

    for versions in by_period.values_mut() {
        versions.sort_by_key(|v| v.knowledge_date);
    }

    let n_periods = by_period.len();
    let n_vintages = vintage_set.len();
    PanelIndex {
        by_period,
        n_vintages,
        n_periods,
        n_facts,
    }
}

/// Load a panel from a CSV file into an index (streaming).
pub fn load_panel_csv<P: AsRef<Path>>(path: P) -> Result<PanelIndex> {
    let mut rdr = csv::ReaderBuilder::new()
        .flexible(false)
        .from_path(path.as_ref())?;
    let headers: Vec<String> = rdr.headers()?.iter().map(|s| s.to_string()).collect();

    let lower: Vec<String> = headers.iter().map(|h| h.to_lowercase()).collect();
    let find = |name: &str| lower.iter().position(|h| h == name);
    let period_idx = find("period").ok_or_else(|| AuditError::MissingPanelColumns {
        got: headers.clone(),
    })?;
    let vintage_idx = find("vintage_date").ok_or_else(|| AuditError::MissingPanelColumns {
        got: headers.clone(),
    })?;
    let value_idx = PANEL_VALUE_ALIASES
        .iter()
        .find_map(|a| find(a))
        .ok_or(AuditError::MissingPanelValueColumn)?;

    let mut facts: Vec<(NaiveDate, NaiveDate, f64)> = Vec::new();
    let mut record = csv::StringRecord::new();
    while rdr.read_record(&mut record)? {
        let get = |idx: usize| record.get(idx).unwrap_or("");
        let period = parse_date("period", get(period_idx))?;
        let vintage = parse_date("vintage_date", get(vintage_idx))?;
        let value = parse_numeric(get(value_idx));
        facts.push((period, vintage, value));
    }
    Ok(build_index(facts))
}

/// Provenance + index for a loaded panel (mirrors `PanelLoad`).
#[derive(Debug, Clone)]
pub struct PanelLoad {
    pub index: PanelIndex,
    pub source: String,
    pub path: Option<String>,
}

/// Locate the repository `data/` directory: honor `BITEMPORAL_DATA_DIR`, else
/// walk up from the current directory looking for `data/unrate_vintages.csv`.
fn data_dir() -> Option<PathBuf> {
    if let Ok(dir) = std::env::var("BITEMPORAL_DATA_DIR") {
        return Some(PathBuf::from(dir));
    }
    let mut cur = std::env::current_dir().ok()?;
    loop {
        let candidate = cur.join("data").join("unrate_vintages.csv");
        if candidate.exists() {
            return Some(cur.join("data"));
        }
        if !cur.pop() {
            return None;
        }
    }
}

fn canonical_string(p: &Path) -> String {
    std::fs::canonicalize(p)
        .map(|c| c.to_string_lossy().into_owned())
        .unwrap_or_else(|_| p.to_string_lossy().into_owned())
}

/// Resolve and load a panel following the Python audit path (no network):
/// explicit path, else full-cache / alfred / demo fallback.
pub fn load_audit_panel(explicit: Option<&str>, demo: bool) -> Result<PanelLoad> {
    if let Some(path) = explicit {
        let index = load_panel_path(Path::new(path))?;
        return Ok(PanelLoad {
            index,
            source: "explicit".to_string(),
            path: Some(path.to_string()),
        });
    }

    let dir = data_dir();

    if !demo {
        if let Some(dir) = &dir {
            let full = dir.join("unrate_vintages_full.csv");
            if full.exists() {
                let index = load_panel_csv(&full)?;
                return Ok(PanelLoad {
                    index,
                    source: "full_cache".to_string(),
                    path: Some(canonical_string(&full)),
                });
            }
            for ext in ["parquet", "csv"] {
                let alfred = dir.join("alfred").join(format!("UNRATE.{ext}"));
                if alfred.exists() {
                    let index = load_panel_path(&alfred)?;
                    return Ok(PanelLoad {
                        index,
                        source: "alfred".to_string(),
                        path: Some(canonical_string(&alfred)),
                    });
                }
            }
        }
    }

    // demo fallback
    let dir = dir.ok_or_else(|| {
        AuditError::Io(std::io::Error::new(
            std::io::ErrorKind::NotFound,
            "could not locate data/unrate_vintages.csv; pass --panel PATH",
        ))
    })?;
    let demo_path = dir.join("unrate_vintages.csv");
    let index = load_panel_csv(&demo_path)?;
    Ok(PanelLoad {
        index,
        source: "demo".to_string(),
        path: Some(canonical_string(&demo_path)),
    })
}

fn load_panel_path(path: &Path) -> Result<PanelIndex> {
    if path
        .extension()
        .map(|e| e.eq_ignore_ascii_case("parquet"))
        .unwrap_or(false)
    {
        // Parquet is gated behind the (currently unimplemented) `parquet`
        // feature; the default audit path and all parity fixtures use CSV.
        return Err(AuditError::ParquetUnsupported(
            path.to_string_lossy().into_owned(),
        ));
    }
    load_panel_csv(path)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn d(y: i32, m: u32, day: u32) -> NaiveDate {
        NaiveDate::from_ymd_opt(y, m, day).unwrap()
    }

    #[test]
    fn as_of_returns_latest_eligible() {
        let versions = vec![
            VersionedValue {
                knowledge_date: d(2018, 1, 1),
                value: 1.0,
            },
            VersionedValue {
                knowledge_date: d(2020, 1, 1),
                value: 2.0,
            },
            VersionedValue {
                knowledge_date: d(2022, 1, 1),
                value: 3.0,
            },
        ];
        assert_eq!(as_of(&versions, d(2017, 1, 1)), None);
        assert_eq!(as_of(&versions, d(2019, 1, 1)).unwrap().value, 1.0);
        assert_eq!(as_of(&versions, d(2020, 1, 1)).unwrap().value, 2.0);
        assert_eq!(as_of(&versions, d(2025, 1, 1)).unwrap().value, 3.0);
    }

    #[test]
    fn dedup_keeps_last_and_drops_nan() {
        let facts = vec![
            (d(2020, 1, 1), d(2020, 2, 1), 1.0),
            (d(2020, 1, 1), d(2020, 2, 1), 9.0), // dup vintage -> last wins
            (d(2020, 1, 1), d(2020, 3, 1), f64::NAN), // dropped
            (d(2020, 1, 1), d(2020, 4, 1), 2.0),
        ];
        let idx = build_index(facts);
        assert_eq!(idx.n_facts(), 2);
        assert_eq!(idx.as_of(d(2020, 1, 1), d(2020, 2, 15)), Some(9.0));
        assert_eq!(idx.as_of(d(2020, 1, 1), d(2020, 5, 1)), Some(2.0));
    }
}
