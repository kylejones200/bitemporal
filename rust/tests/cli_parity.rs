//! CLI contract parity: flags, exit codes, output routing.

mod common;

use std::process::Command;

use common::{demo_panel, fixture, sample_backtest};

fn bin() -> Command {
    Command::new(env!("CARGO_BIN_EXE_bitemporal"))
}

#[test]
fn strict_fail_exits_2() {
    let out = bin()
        .args(["audit"])
        .arg(sample_backtest())
        .arg("--panel")
        .arg(demo_panel())
        .args(["--threshold", "4.8", "--strict"])
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(2));
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(stdout.contains("VERDICT: FAIL"));
}

#[test]
fn strict_pass_exits_0() {
    let out = bin()
        .args(["audit"])
        .arg(fixture("clean.csv"))
        .arg("--panel")
        .arg(demo_panel())
        .arg("--strict")
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(0));
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(stdout.contains("VERDICT: PASS"));
}

#[test]
fn json_only_emits_attestation() {
    let out = bin()
        .args(["audit"])
        .arg(sample_backtest())
        .arg("--panel")
        .arg(demo_panel())
        .args(["--threshold", "4.8", "--json"])
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(0));
    let parsed: serde_json::Value =
        serde_json::from_slice(&out.stdout).expect("stdout is pure JSON");
    assert_eq!(parsed["tool"], "bitemporal-audit");
}

#[test]
fn predictions_alias_works() {
    let mut cmd = bin();
    cmd.args(["audit", "--predictions"])
        .arg(sample_backtest())
        .arg("--panel")
        .arg(demo_panel())
        .args(["--threshold", "4.8"]);
    let out = cmd.output().unwrap();
    assert_eq!(out.status.code(), Some(0));
    assert!(String::from_utf8_lossy(&out.stdout).contains("VERDICT: FAIL"));
}

#[test]
fn positional_and_predictions_together_error() {
    let out = bin()
        .args(["audit"])
        .arg(sample_backtest())
        .arg("--predictions")
        .arg(sample_backtest())
        .arg("--panel")
        .arg(demo_panel())
        .output()
        .unwrap();
    assert_ne!(out.status.code(), Some(0));
    assert_ne!(out.status.code(), Some(2));
    assert!(String::from_utf8_lossy(&out.stderr).contains("error:"));
}

#[test]
fn missing_input_file_errors() {
    let out = bin()
        .args(["audit", "/no/such/file.csv", "--panel"])
        .arg(demo_panel())
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&out.stderr).contains("error:"));
}

#[test]
fn invalid_dates_error_nonzero() {
    let out = bin()
        .args(["audit"])
        .arg(fixture("invalid_dates.csv"))
        .arg("--panel")
        .arg(fixture("mini_panel.csv"))
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(1));
}
