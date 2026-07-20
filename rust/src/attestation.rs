//! Machine-verifiable attestation — the seed of an "As-Known Certified" record.
//!
//! Preserves the Python attestation schema from `build_attestation` in
//! `src/bitemporal/audit.py`, adding a leading `schema_version` field. Field
//! order matches Python (serde serializes struct fields in declaration order).

use chrono::Utc;
use serde::Serialize;

use crate::audit::AuditResult;
use crate::hash::sha256_file;
use crate::metrics::{finite_or_none, normalize_zero};

pub const TOOL_NAME: &str = "bitemporal-audit";
pub const TOOL_VERSION: &str = "0.1.0";
pub const SCHEMA_VERSION: &str = "1.0";
pub const METHOD: &str = "as_of(period, decision_date) reconstruction over bitemporal panel";

#[derive(Debug, Serialize)]
pub struct InputBlock {
    pub path: Option<String>,
    pub sha256: Option<String>,
    pub n_rows: usize,
}

#[derive(Debug, Serialize)]
pub struct PanelBlock {
    pub source: String,
    pub path: Option<String>,
    pub sha256: Option<String>,
    pub n_vintages: Option<usize>,
}

#[derive(Debug, Serialize)]
pub struct KnowledgeTimeCheck {
    pub impossible_features: usize,
    pub revised_features: usize,
    pub clean_features: usize,
    pub mean_abs_leak: f64,
    pub max_abs_leak: f64,
    pub premature_triggers: Option<usize>,
}

#[derive(Debug, Serialize)]
pub struct Metrics {
    pub reported_auc: Option<f64>,
    pub as_known_auc: Option<f64>,
    pub auc_delta: Option<f64>,
    pub reported_accuracy: Option<f64>,
    pub as_known_accuracy: Option<f64>,
    pub profitable_trades: Option<usize>,
    pub revised_dependent_trades: Option<usize>,
}

#[derive(Debug, Serialize)]
pub struct Attestation {
    pub schema_version: String,
    pub as_known_certified: bool,
    pub verdict: String,
    pub tool: String,
    pub tool_version: String,
    pub generated_at: String,
    pub method: String,
    pub input: InputBlock,
    pub panel: PanelBlock,
    pub knowledge_time_check: KnowledgeTimeCheck,
    pub metrics: Metrics,
}

/// Parameters describing where the audited data came from.
pub struct AttestationInputs<'a> {
    pub input_path: Option<&'a str>,
    pub panel_source: &'a str,
    pub panel_path: Option<&'a str>,
    pub panel_n_vintages: Option<usize>,
}

/// Build the attestation for a completed audit.
pub fn build_attestation(result: &AuditResult, inputs: &AttestationInputs) -> Attestation {
    let input_sha = inputs.input_path.and_then(sha256_file);
    let panel_sha = inputs.panel_path.and_then(sha256_file);
    let passed = result.passed();

    Attestation {
        schema_version: SCHEMA_VERSION.to_string(),
        as_known_certified: passed,
        verdict: result.verdict().as_token().to_string(),
        tool: TOOL_NAME.to_string(),
        tool_version: TOOL_VERSION.to_string(),
        generated_at: Utc::now().to_rfc3339(),
        method: METHOD.to_string(),
        input: InputBlock {
            path: inputs.input_path.map(|s| s.to_string()),
            sha256: input_sha,
            n_rows: result.n_rows,
        },
        panel: PanelBlock {
            source: inputs.panel_source.to_string(),
            path: inputs.panel_path.map(|s| s.to_string()),
            sha256: panel_sha,
            n_vintages: inputs.panel_n_vintages,
        },
        knowledge_time_check: KnowledgeTimeCheck {
            impossible_features: result.n_impossible,
            revised_features: result.n_revised,
            clean_features: result.n_ok,
            mean_abs_leak: normalize_zero(result.mean_abs_leak),
            max_abs_leak: normalize_zero(result.max_abs_leak),
            premature_triggers: result.premature_triggers,
        },
        metrics: Metrics {
            reported_auc: result.reported_auc.and_then(finite_or_none),
            as_known_auc: result.as_known_auc.and_then(finite_or_none),
            auc_delta: result.auc_delta().and_then(finite_or_none),
            reported_accuracy: result.reported_accuracy.and_then(finite_or_none),
            as_known_accuracy: result.as_known_accuracy.and_then(finite_or_none),
            profitable_trades: result.profitable_trades,
            revised_dependent_trades: result.revised_dependent_trades,
        },
    }
}

/// Serialize the attestation as pretty JSON (2-space indent, like Python
/// `json.dumps(indent=2)`). Guaranteed to contain no `NaN`/`Infinity`.
pub fn attestation_json(att: &Attestation) -> String {
    serde_json::to_string_pretty(att).expect("attestation serializes")
}
