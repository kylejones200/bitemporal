//! Native Rust engine for the bitemporal leak auditor.
//!
//! This crate is a faithful port of `src/bitemporal/audit.py` (and its panel /
//! series dependencies). The Python implementation remains the behavioral
//! oracle; see `docs/rust-port/behavioral-contract.md`.
//!
//! Business rules live here in the library; the CLI (`main.rs` / `cli.rs`) only
//! parses arguments and presents results.

pub mod aliases;
pub mod attestation;
pub mod audit;
pub mod cli;
pub mod dates;
pub mod error;
pub mod hash;
pub mod input;
pub mod metrics;
pub mod panel;
pub mod report;
pub mod verdict;

pub use audit::{audit_features, AuditOptions, AuditResult, AuditedRecord, KnowledgeStatus};
pub use error::{AuditError, Result};
pub use input::{load_audit_frame, AuditFrame, AuditInputRecord};
pub use panel::{load_audit_panel, PanelIndex, PanelLoad, VersionedValue};
pub use verdict::Verdict;
