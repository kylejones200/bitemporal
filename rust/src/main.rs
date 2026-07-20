//! `bitemporal` native binary entry point.

use bitemporal_audit::cli;
use clap::Parser;

fn main() {
    let cli = cli::Cli::parse();
    let code = cli::run(cli);
    std::process::exit(code);
}
