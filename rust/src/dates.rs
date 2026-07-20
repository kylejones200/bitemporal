//! Date parsing that mirrors the subset of `pandas.to_datetime` the bundled
//! data exercises: ISO dates (`YYYY-MM-DD`) and ISO datetimes (time truncated
//! to the date). Unparseable dates are an error, matching pandas'
//! `errors="raise"` default.

use crate::error::{AuditError, Result};
use chrono::NaiveDate;

/// Parse a date cell into a [`NaiveDate`].
///
/// Accepts `YYYY-MM-DD` and `YYYY-MM-DD[ T]HH:MM:SS[.fff]`; the time component
/// is discarded (all bitemporal comparisons are at date granularity, matching
/// the bundled data). Leading/trailing whitespace is trimmed.
pub fn parse_date(column: &str, raw: &str) -> Result<NaiveDate> {
    let s = raw.trim();
    if s.is_empty() {
        return Err(AuditError::BadDate {
            column: column.to_string(),
            value: raw.to_string(),
        });
    }
    // Fast path: plain ISO date.
    if let Ok(d) = NaiveDate::parse_from_str(s, "%Y-%m-%d") {
        return Ok(d);
    }
    // Datetime forms: take the date portion before the time separator.
    let date_part = s.split(['T', ' ']).next().unwrap_or(s);
    if let Ok(d) = NaiveDate::parse_from_str(date_part, "%Y-%m-%d") {
        return Ok(d);
    }
    // Slash-separated ISO (YYYY/MM/DD).
    if let Ok(d) = NaiveDate::parse_from_str(date_part, "%Y/%m/%d") {
        return Ok(d);
    }
    Err(AuditError::BadDate {
        column: column.to_string(),
        value: raw.to_string(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_iso_date() {
        assert_eq!(
            parse_date("period", "2020-04-01").unwrap(),
            NaiveDate::from_ymd_opt(2020, 4, 1).unwrap()
        );
    }

    #[test]
    fn parses_iso_datetime_truncating_time() {
        assert_eq!(
            parse_date("period", "2020-04-01 12:34:56").unwrap(),
            NaiveDate::from_ymd_opt(2020, 4, 1).unwrap()
        );
        assert_eq!(
            parse_date("period", "2020-04-01T00:00:00").unwrap(),
            NaiveDate::from_ymd_opt(2020, 4, 1).unwrap()
        );
    }

    #[test]
    fn trims_whitespace() {
        assert_eq!(
            parse_date("period", "  2020-04-01  ").unwrap(),
            NaiveDate::from_ymd_opt(2020, 4, 1).unwrap()
        );
    }

    #[test]
    fn rejects_garbage() {
        assert!(parse_date("period", "not-a-date").is_err());
        assert!(parse_date("period", "").is_err());
        assert!(parse_date("period", "2020-13-99").is_err());
    }
}
