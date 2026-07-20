//! Error types for the bitemporal audit engine.

use thiserror::Error;

/// Errors that can occur while loading input, loading a panel, or auditing.
///
/// These map to non-zero (non-2) CLI exit codes: they represent malformed
/// input, missing files, or parse failures — never a FAIL verdict, which is a
/// valid audit result.
#[derive(Debug, Error)]
pub enum AuditError {
    /// The audit input is missing one of the required canonical columns.
    #[error("audit table needs decision_date, period, and used_value columns (got {got:?})")]
    MissingRequiredColumns { got: Vec<String> },

    /// The panel frame is missing `period` or `vintage_date`.
    #[error("frame needs period and vintage_date columns (got {got:?})")]
    MissingPanelColumns { got: Vec<String> },

    /// The panel frame has no recognizable value column.
    #[error("frame needs a value column (unrate/value/production_boe/proved_reserves_bn_boe)")]
    MissingPanelValueColumn,

    /// A date cell could not be parsed (pandas `to_datetime` would raise).
    #[error("could not parse date {value:?} in column {column:?}")]
    BadDate { column: String, value: String },

    /// The positional input and `--predictions` were both supplied.
    #[error("both a positional input and --predictions were supplied for the audit table")]
    DuplicateInput,

    /// No input path was supplied at all.
    #[error("no audit input provided (positional path or --predictions)")]
    MissingInput,

    /// A parquet panel was requested but the crate was built without the feature.
    #[error("parquet panel support is not enabled (build with --features parquet): {0}")]
    ParquetUnsupported(String),

    /// Wrapped CSV parsing failure.
    #[error("csv error: {0}")]
    Csv(#[from] csv::Error),

    /// Wrapped IO failure.
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
}

/// Convenience result alias.
pub type Result<T> = std::result::Result<T, AuditError>;
