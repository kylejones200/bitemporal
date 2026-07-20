//! Shared helpers for integration tests.

#![allow(dead_code)]

use std::path::PathBuf;

/// Repository root (the parent of the `rust/` crate directory).
pub fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("rust/ has a parent")
        .to_path_buf()
}

/// Path to a file under `rust/tests/fixtures/`.
pub fn fixture(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join("fixtures")
        .join(name)
}

/// The bundled demo panel.
pub fn demo_panel() -> PathBuf {
    repo_root().join("data").join("unrate_vintages.csv")
}

/// The bundled sample backtest.
pub fn sample_backtest() -> PathBuf {
    repo_root().join("examples").join("sample_backtest.csv")
}
