//! Local selection of useful metadata; raw log curves never go to the provider.
use regex::Regex;
use serde_json::json;
use std::{collections::HashSet, sync::LazyLock};

const MAX_METADATA: usize = 12000;
const MAX_LINE: usize = 1024;

static FIELD: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"(?ix)^\s*(?:[<\#;]\s*)?(?:",
        r"участок\s+работ|№\s*скв\w*|скважин\w*|назван\w*|имя|",
        r"насел[её]н\w*\s+пункт|пос[её]лок|деревня|село|город|адрес|местополож\w*|район|область|",
        r"широта|долгота|коорд\w*|с\.?\s*ш\.?|в\.?\s*д\.?|",
        r"глубин\w*|забой|фильтр\w*|деб[ие]т|статическ\w*|динамическ\w*|уровень\w*|",
        r"водонос\w*|литолог\w*|конструкц\w*|диаметр\w*|обсад\w*|дата|примечан\w*|коммент\w*|",
        r"расстояние\s+от\s+точки\s+отбивки\s+меток\s+до\s+устья\s+скважины|",
        r"well|loc|fld|cnty|prov|stat|ctry|uwi|api|name|location|address|settlement|",
        r"lat(?:itude)?|lng|lon(?:gitude)?|long|coord(?:inates)?|",
        r"depth|td|strt|stop|step|null|wrap|filter\w*|debit|yield|flow|date|comments?|remark\w*",
        r")(?:\b|[.:>])"
    ))
    .unwrap()
});
static DEPTH: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)^(?:глубина|depth|dept|deph)(?:\b|[.(])").unwrap());

pub(super) struct Summary {
    pub content: String,
    pub warnings: Vec<String>,
}

/// Keep source labels/units verbatim so conflicting values remain visible to the AI.
pub(super) fn summarize(text: &str, las: bool) -> Summary {
    let mut metadata = Vec::new();
    let mut seen = HashSet::new();
    let mut size = 0;
    let mut limited = false;
    let mut section = String::new();
    let mut first_curve = true;
    let mut depth_column = None;
    let mut depth_unit = String::new();
    let mut awaiting_units = false;
    let mut null = -999.25;
    let mut wrapped = false;
    let mut minimum = f64::INFINITY;
    let mut maximum = f64::NEG_INFINITY;
    let mut count = 0usize;

    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() {
            continue;
        }
        if las && line.starts_with('~') {
            section = line[1..].trim().to_ascii_uppercase();
            if section.starts_with('C') {
                first_curve = true;
                depth_column = None;
            }
            continue;
        }
        if las && line.starts_with('#') {
            continue;
        }
        if las && section.starts_with('C') {
            if first_curve {
                first_curve = false;
                if DEPTH.is_match(line) {
                    depth_column = Some(0);
                    depth_unit = line
                        .split_once('.')
                        .map(|(_, rest)| {
                            rest.split(':')
                                .next()
                                .unwrap_or("")
                                .split_whitespace()
                                .next()
                                .unwrap_or("")
                                .trim_end_matches(':')
                                .to_string()
                        })
                        .unwrap_or_default();
                }
            }
            continue;
        }
        let columns: Vec<_> = line.split_whitespace().collect();
        let is_data = !las || (section.starts_with('A') && !wrapped);
        if is_data {
            // CAR/GIS tables must explicitly identify the depth column.
            if !las {
                if let Some(index) = columns
                    .iter()
                    .position(|v| DEPTH.is_match(v.trim_matches('"')))
                    && !line.contains([':', '='])
                    && columns.iter().all(|v| number(v).is_none())
                {
                    depth_column = Some(index);
                    depth_unit.clear();
                    awaiting_units = true;
                } else if awaiting_units {
                    if let Some(unit) = depth_column
                        .and_then(|index| columns.get(index))
                        .and_then(|v| unit(v))
                    {
                        depth_unit = unit.into();
                    }
                    awaiting_units = false;
                }
            }
            if let Some(index) = depth_column
                && columns.len() > index
                && columns.iter().all(|v| number(v).is_some())
            {
                let depth = number(columns[index]).unwrap();
                if depth >= 0.0 && depth != null {
                    minimum = minimum.min(depth);
                    maximum = maximum.max(depth);
                    count += 1;
                }
                continue;
            }
        }
        if las && section.starts_with('A') {
            continue;
        }
        if FIELD.is_match(line) {
            if las && line.to_ascii_uppercase().starts_with("WRAP.") {
                wrapped = line.split_once('.').is_some_and(|(_, rest)| {
                    rest.split(':')
                        .next()
                        .unwrap_or("")
                        .trim()
                        .eq_ignore_ascii_case("YES")
                });
            }
            if las && line.to_ascii_uppercase().starts_with("NULL.") {
                null = line
                    .split_once('.')
                    .and_then(|(_, rest)| {
                        rest.split(':').next()?.split_whitespace().find_map(number)
                    })
                    .unwrap_or(null);
            }
            // Normalize control/whitespace and bound both individual fields and total context.
            let printable: String = line
                .chars()
                .filter(|c| !c.is_control() || c.is_whitespace())
                .collect();
            let normalized = printable.split_whitespace().collect::<Vec<_>>().join(" ");
            let mut end = normalized.len().min(MAX_LINE);
            while !normalized.is_char_boundary(end) {
                end -= 1;
            }
            limited |= end < normalized.len();
            let selected = &normalized[..end];
            if !seen.contains(selected) {
                if size + selected.len() > MAX_METADATA {
                    limited = true;
                    continue;
                }
                size += selected.len();
                seen.insert(selected.to_string());
                metadata.push(selected.to_string());
            }
        }
    }
    let mut warnings = Vec::new();
    if limited {
        warnings.push(
            "Часть метаданных сокращена из-за лимита сводки. Проверьте исходный файл.".into(),
        );
    }
    if metadata.is_empty() && count == 0 {
        warnings.push("Локальный парсер не распознал полезные поля. Проверьте файл и уточните данные вручную.".into());
    }
    Summary {
        content: json!({
            "metadata": metadata,
            "measured_depth_range": if count > 0 { json!({
                "min": minimum, "max": maximum, "samples": count,
                "unit": if depth_unit.is_empty() { None } else { Some(depth_unit) }
            }) } else { serde_json::Value::Null },
            "notes": "Локальная сводка. Таблицы кривых исключены. Диапазон глубин — только интервал измерений, не подтверждённая полная глубина скважины. Единицы без явного указания неизвестны. Имя файла — подсказка для названия/места, не источник координат.",
            "metadata_limited": limited
        }).to_string(),
        warnings,
    }
}

fn number(value: &str) -> Option<f64> {
    value
        .replace(',', ".")
        .parse::<f64>()
        .ok()
        .filter(|v| v.is_finite())
}

fn unit(value: &str) -> Option<&'static str> {
    match value.trim_matches('"').to_lowercase().as_str() {
        "m" | "м" | "meters" | "metres" | "метры" => Some("m"),
        "ft" | "feet" | "foot" | "футы" => Some("ft"),
        "cm" | "см" => Some("cm"),
        "mm" | "мм" => Some("mm"),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    #[test]
    fn car_keeps_useful_fields_and_reduces_the_entire_curve_to_a_depth_range() {
        let raw = format!(
            "Участок работ 009_васкелово\n№ скв 009\nПосёлок: Васкелово\nГлубина: 150 м\nФильтры: 120–140 м\nДебит: 2 м3/ч\nГамма Глубина\n{}\n7 140,5\nПримечание: вода прозрачная",
            "987654321 12.5\n".repeat(10000)
        );
        let summary = summarize(&raw, false);
        assert!(summary.warnings.is_empty());
        assert!(summary.content.len() < 2000);
        assert!(!summary.content.contains("987654321"));
        for field in [
            "Васкелово",
            "150 м",
            "120–140 м",
            "2 м3/ч",
            "вода прозрачная",
        ] {
            assert!(summary.content.contains(field), "{field}");
        }
        let value: Value = serde_json::from_str(&summary.content).unwrap();
        assert_eq!(value["measured_depth_range"]["min"], 12.5);
        assert_eq!(value["measured_depth_range"]["max"], 140.5);
        assert_eq!(value["measured_depth_range"]["samples"], 10001);
        assert!(value["measured_depth_range"]["unit"].is_null());
    }

    #[test]
    fn las_preserves_source_fields_units_and_excludes_null_depths_and_curve_metadata() {
        let raw = "~V\nWRAP. NO : unwrapped\n~W\nWELL. 1373 :СКВАЖИНА\nLOC. Юкки :ПОЛОЖЕНИЕ\nSTOP.FT 500 :end\nNULL. 9999 :missing\n~C\nDEPT.FT :depth\nGR.API :gamma\n~A\n100 45\n500 78\n9999 1\n-999.25 1\n";
        let summary = summarize(raw, true);
        let value: Value = serde_json::from_str(&summary.content).unwrap();
        assert!(summary.content.contains("Юкки"));
        assert!(summary.content.contains("STOP.FT 500"));
        assert!(!summary.content.contains("GR.API"));
        assert_eq!(
            value["measured_depth_range"],
            json!({"min":100.0,"max":500.0,"samples":2,"unit":"FT"})
        );
    }

    #[test]
    fn car_quoted_column_names_and_units_keep_measured_depth_and_mouth_offset() {
        // Same layout as the supplied CAR, with identifying details replaced.
        let raw = "Участок работ 2418.посёлок.улица 7.\nДата 15.12.2026\n№ скв 2418.посёлок.улица 7.\nРасстояние от точки отбивки меток до устья скважины -1.9\n\nГлубина Гамма КС ПС Скорость Метка\n\"Depth\" \"Gamma\" \"KS\" \"PS\" \"м/ч\" \"№№\"\n\"Meters\" \"mkR/h\" \"mV\" \"mV\" \"v\" \"№№\"\n1.94 35 4886.89 682.00 6.00 0.00\n90.49 58 264.16 744.00 288.00 8.00";
        let (encoded, _, _) = encoding_rs::WINDOWS_1251.encode(raw);
        let summary = summarize(&super::super::text(&encoded), false);
        let value: Value = serde_json::from_str(&summary.content).unwrap();
        assert_eq!(
            value["measured_depth_range"],
            json!({"min":1.94,"max":90.49,"samples":2,"unit":"m"})
        );
        assert!(summary.content.contains("-1.9"));
        assert!(summary.content.contains("улица 7"));
        assert!(!summary.content.contains("4886.89"));
        assert!(summary.warnings.is_empty());
    }

    #[test]
    fn unknown_or_wrapped_depth_columns_do_not_invent_depth() {
        for (raw, las) in [
            ("1 999\n2 888", false),
            ("~C\nGR.API :gamma\nDEPT.M :depth\n~A\n1 999\n2 888", true),
            (
                "~V\nWRAP. YES\n~C\nDEPT.M :depth\nGR.API :gamma\n~A\n100\n9999\n101\n8888",
                true,
            ),
        ] {
            let summary = summarize(raw, las);
            let value: Value = serde_json::from_str(&summary.content).unwrap();
            assert!(value["measured_depth_range"].is_null());
            assert!(!summary.content.contains("999"));
        }
    }

    #[test]
    fn las_without_units_does_not_use_the_curve_description_as_a_unit() {
        let summary = summarize("~C\nDEPT. :depth\n~A\n1 8\n2 9", true);
        let value: Value = serde_json::from_str(&summary.content).unwrap();
        assert_eq!(value["measured_depth_range"]["max"], 2.0);
        assert!(value["measured_depth_range"]["unit"].is_null());
    }

    #[test]
    fn unknown_data_is_not_forwarded_and_limits_are_explicit_and_utf8_safe() {
        let summary = summarize("private raw blob", false);
        assert!(!summary.content.contains("private raw blob"));
        assert_eq!(summary.warnings.len(), 1);
        let raw = (0..100)
            .map(|i| format!("Комментарий: {i} {}", "я".repeat(800)))
            .collect::<Vec<_>>()
            .join("\n");
        let summary = summarize(&raw, false);
        assert_eq!(summary.warnings.len(), 1);
        assert!(summary.content.len() < 24000);
        let value: Value = serde_json::from_str(&summary.content).unwrap();
        assert_eq!(value["metadata_limited"], true);
    }
}
