//! Command-line interface: argument parsing and presentation only.
//!
//! Business logic lives in the library. Mirrors the `bitemporal audit`
//! subcommand from `src/bitemporal/cli.py`.

use std::fs;
use std::path::Path;

use clap::{Parser, Subcommand};

use crate::attestation::{attestation_json, build_attestation, AttestationInputs};
use crate::audit::{audit_features, AuditOptions, AuditedRecord};
use crate::error::{AuditError, Result};
use crate::input::load_audit_frame;
use crate::metrics::DEFAULT_TOL;
use crate::panel::load_audit_panel;
use crate::report::format_report;

/// Bitemporal toolkit — native Rust audit engine.
#[derive(Debug, Parser)]
#[command(
    name = "bitemporal",
    version,
    about = "Bitemporal leak auditor (native Rust engine)"
)]
pub struct Cli {
    #[command(subcommand)]
    pub command: Command,
}

#[derive(Debug, Subcommand)]
pub enum Command {
    /// Leak-audit a backtest/feature table against a bitemporal panel.
    Audit(AuditArgs),
}

#[derive(Debug, Parser)]
pub struct AuditArgs {
    /// Predictions/features CSV to audit (positional).
    #[arg(value_name = "INPUT")]
    pub input: Option<String>,

    /// Predictions/features CSV to audit (alias for the positional INPUT).
    #[arg(long)]
    pub predictions: Option<String>,

    /// Bitemporal panel CSV (default: bundled UNRATE panel).
    #[arg(long)]
    pub panel: Option<String>,

    /// Force the bundled demo panel as truth source.
    #[arg(long)]
    pub demo: bool,

    /// Turn the feature into a trigger rule (value >= threshold).
    #[arg(long)]
    pub threshold: Option<f64>,

    /// Trigger fires when value <= threshold instead of >=.
    #[arg(long = "lower-triggers")]
    pub lower_triggers: bool,

    /// Write JSON attestation to this path.
    #[arg(long)]
    pub attest: Option<String>,

    /// Write row-level audit CSV to this path.
    #[arg(long)]
    pub detail: Option<String>,

    /// Exit non-zero when the audit fails (for CI/governance gates).
    #[arg(long)]
    pub strict: bool,

    /// Emit attestation JSON only.
    #[arg(long)]
    pub json: bool,
}

/// Run the CLI, returning the process exit code.
///
/// `0` = PASS (or FAIL without `--strict`); `2` = FAIL with `--strict`;
/// `1` = malformed input / missing file / parse failure.
pub fn run(cli: Cli) -> i32 {
    match cli.command {
        Command::Audit(args) => match run_audit(args) {
            Ok(code) => code,
            Err(e) => {
                eprintln!("error: {e}");
                1
            }
        },
    }
}

fn resolve_input(args: &AuditArgs) -> Result<String> {
    match (&args.input, &args.predictions) {
        (Some(_), Some(_)) => Err(AuditError::DuplicateInput),
        (Some(p), None) | (None, Some(p)) => Ok(p.clone()),
        (None, None) => Err(AuditError::MissingInput),
    }
}

fn run_audit(args: AuditArgs) -> Result<i32> {
    let input = resolve_input(&args)?;
    let timing = std::env::var("BITEMPORAL_TIMING").is_ok();
    let t0 = std::time::Instant::now();

    let panel = load_audit_panel(args.panel.as_deref(), args.demo)?;
    let t_panel = t0.elapsed();
    let frame = load_audit_frame(&input)?;
    let t_input = t0.elapsed();

    let opts = AuditOptions {
        threshold: args.threshold,
        higher_triggers: !args.lower_triggers,
        tol: DEFAULT_TOL,
    };
    let result = audit_features(&panel.index, &frame, opts);
    let t_audit = t0.elapsed();

    let panel_label = format!("{} ({} vintages)", panel.source, panel.index.n_vintages());
    if !args.json {
        println!("{}", format_report(&result, &panel_label));
    }

    let attestation = build_attestation(
        &result,
        &AttestationInputs {
            input_path: Some(input.as_str()),
            panel_source: panel.source.as_str(),
            panel_path: panel.path.as_deref(),
            panel_n_vintages: Some(panel.index.n_vintages()),
        },
    );

    let json_text = attestation_json(&attestation);
    let t_attest = t0.elapsed();

    if timing {
        let ms = |a: std::time::Duration, b: std::time::Duration| {
            (a.as_secs_f64() - b.as_secs_f64()) * 1000.0
        };
        eprintln!(
            "{{\"panel_build_ms\":{:.3},\"input_ms\":{:.3},\"audit_ms\":{:.3},\"attest_ms\":{:.3},\"total_ms\":{:.3},\"n_rows\":{}}}",
            t_panel.as_secs_f64() * 1000.0,
            ms(t_input, t_panel),
            ms(t_audit, t_input),
            ms(t_attest, t_audit),
            t_attest.as_secs_f64() * 1000.0,
            result.n_rows,
        );
    }

    if args.json {
        println!("{json_text}");
    }

    if let Some(attest_path) = &args.attest {
        fs::write(attest_path, &json_text)?;
        if !args.json {
            println!("\nattestation written -> {attest_path}");
        }
    }

    if let Some(detail_path) = &args.detail {
        write_detail(
            detail_path,
            &result.detail,
            frame.has_outcome,
            frame.has_prediction,
        )?;
        if !args.json {
            println!("row-level detail written -> {detail_path}");
        }
    }

    if args.strict && !result.passed() {
        Ok(2)
    } else {
        Ok(0)
    }
}

fn fmt_num(x: f64) -> String {
    if x.is_nan() {
        String::new()
    } else {
        x.to_string()
    }
}

fn write_detail(
    path: &str,
    detail: &[AuditedRecord],
    has_outcome: bool,
    has_prediction: bool,
) -> Result<()> {
    let mut wtr = csv::Writer::from_path(Path::new(path))?;
    let mut header = vec!["decision_date", "period", "used_value"];
    if has_outcome {
        header.push("outcome");
    }
    if has_prediction {
        header.push("prediction");
    }
    header.extend_from_slice(&["as_known_value", "status", "leak"]);
    wtr.write_record(&header)?;

    for d in detail {
        let mut row: Vec<String> = vec![
            d.input.decision_date.to_string(),
            d.input.period.to_string(),
            fmt_num(d.input.used_value),
        ];
        if has_outcome {
            row.push(fmt_num(d.input.outcome));
        }
        if has_prediction {
            row.push(fmt_num(d.input.prediction));
        }
        row.push(match d.as_known_value {
            Some(v) => fmt_num(v),
            None => String::new(),
        });
        row.push(d.status.as_str().to_string());
        row.push(match d.leak {
            Some(v) => fmt_num(v),
            None => String::new(),
        });
        wtr.write_record(&row)?;
    }
    wtr.flush()?;
    Ok(())
}
