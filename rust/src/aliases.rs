//! Canonical column alias registry.
//!
//! Mirrors `normalize_audit_frame` in `src/bitemporal/audit.py`: header names
//! are lower-cased and trimmed, then each canonical field resolves to the
//! **first** alias present in priority order. Collisions on the lower-cased key
//! keep the **last** matching column (Python dict-comprehension semantics).

use std::collections::HashMap;

/// Canonical audit-input fields.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Field {
    DecisionDate,
    Period,
    UsedValue,
    Outcome,
    Prediction,
}

/// Alias priority lists for audit-input columns (order matters).
pub const DECISION_ALIASES: &[&str] = &[
    "decision_date",
    "decision",
    "asof",
    "as_of",
    "knowledge_date",
];
pub const PERIOD_ALIASES: &[&str] = &["period", "obs_date", "valid_date", "date"];
pub const VALUE_ALIASES: &[&str] = &["used_value", "value", "feature_value", "feature"];
pub const OUTCOME_ALIASES: &[&str] = &["outcome", "label", "target", "y"];
pub const PRED_ALIASES: &[&str] = &["prediction", "signal", "score", "pred"];

/// Alias priority lists for panel value columns.
pub const PANEL_VALUE_ALIASES: &[&str] = &[
    "unrate",
    "value",
    "production_boe",
    "proved_reserves_bn_boe",
];

/// Aliases for a canonical field.
pub fn aliases_for(field: Field) -> &'static [&'static str] {
    match field {
        Field::DecisionDate => DECISION_ALIASES,
        Field::Period => PERIOD_ALIASES,
        Field::UsedValue => VALUE_ALIASES,
        Field::Outcome => OUTCOME_ALIASES,
        Field::Prediction => PRED_ALIASES,
    }
}

/// Build a lower-cased+trimmed header map: `lower(header) -> column index`.
///
/// On collision the **last** column wins, matching Python's
/// `{c.lower().strip(): c for c in columns}`.
pub fn header_map(headers: &[String]) -> HashMap<String, usize> {
    let mut map = HashMap::with_capacity(headers.len());
    for (idx, h) in headers.iter().enumerate() {
        map.insert(h.to_lowercase().trim().to_string(), idx);
    }
    map
}

/// Resolve a canonical field to a column index, using the first alias present.
pub fn pick(map: &HashMap<String, usize>, aliases: &[&str]) -> Option<usize> {
    for a in aliases {
        if let Some(&idx) = map.get(*a) {
            return Some(idx);
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_by_priority() {
        let headers = vec![
            "asof".to_string(),
            "obs_date".to_string(),
            "feature_value".to_string(),
            "label".to_string(),
        ];
        let map = header_map(&headers);
        assert_eq!(pick(&map, DECISION_ALIASES), Some(0));
        assert_eq!(pick(&map, PERIOD_ALIASES), Some(1));
        assert_eq!(pick(&map, VALUE_ALIASES), Some(2));
        assert_eq!(pick(&map, OUTCOME_ALIASES), Some(3));
        assert_eq!(pick(&map, PRED_ALIASES), None);
    }

    #[test]
    fn first_alias_wins_on_multiple_present() {
        // both used_value and value present -> used_value wins (higher priority)
        let headers = vec![
            "value".to_string(),
            "used_value".to_string(),
            "period".to_string(),
            "decision_date".to_string(),
        ];
        let map = header_map(&headers);
        assert_eq!(pick(&map, VALUE_ALIASES), Some(1));
    }

    #[test]
    fn case_insensitive_and_trimmed() {
        let headers = vec![
            "  Decision_Date ".to_string(),
            "PERIOD".to_string(),
            "Used_Value".to_string(),
        ];
        let map = header_map(&headers);
        assert_eq!(pick(&map, DECISION_ALIASES), Some(0));
        assert_eq!(pick(&map, PERIOD_ALIASES), Some(1));
        assert_eq!(pick(&map, VALUE_ALIASES), Some(2));
    }
}
