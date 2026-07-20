//! PASS/FAIL verdict.

/// The audit verdict. `PASS` iff there are no impossible and no revised
/// features (mirrors `AuditResult.passed`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    Pass,
    Fail,
}

impl Verdict {
    pub fn from_passed(passed: bool) -> Self {
        if passed {
            Verdict::Pass
        } else {
            Verdict::Fail
        }
    }

    /// Machine token used in the attestation (`"PASS"` / `"FAIL"`).
    pub fn as_token(&self) -> &'static str {
        match self {
            Verdict::Pass => "PASS",
            Verdict::Fail => "FAIL",
        }
    }

    /// Human phrase used in the report.
    pub fn as_phrase(&self) -> &'static str {
        match self {
            Verdict::Pass => "PASS — As-Known consistent",
            Verdict::Fail => "FAIL — used future information",
        }
    }

    pub fn passed(&self) -> bool {
        matches!(self, Verdict::Pass)
    }
}
