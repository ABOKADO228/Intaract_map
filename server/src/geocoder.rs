//! Settlement geocoding via OpenStreetMap Nominatim, strictly restricted to
//! Saint Petersburg and Leningrad Oblast (ЛО) and prioritized near existing wells.
use crate::Point;
use regex::Regex;
use serde::Deserialize;
use std::{collections::HashSet, sync::LazyLock, time::Duration};

const DEFAULT_GEOCODER_URL: &str = "https://nominatim.openstreetmap.org/search";

// Strict geographic bounds of Saint Petersburg and Leningrad Oblast (ЛО).
pub(crate) const LO_LEFT: f64 = 27.75;
pub(crate) const LO_TOP: f64 = 61.35;
pub(crate) const LO_RIGHT: f64 = 35.75;
pub(crate) const LO_BOTTOM: f64 = 58.40;
pub(crate) const LO_CENTER_LAT: f64 = 59.9343;
pub(crate) const LO_CENTER_LNG: f64 = 30.3351;

static SIGNED_NUMBER: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"-?\d+(?:[.,]\d+)?").unwrap());

static STRIP_BOREHOLE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?iu)(?:\b(?:скв(?:ажина)?|well|bh)\b\.?\s*№?\s*[\w./-]*|№\s*[\w./-]+)").unwrap()
});
static STRIP_TRAILING_RUN: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?iu)(?:[_\s.-]+\d{1,2}[а-яa-z]?)+$").unwrap());
static STRIP_LEADING_NUMS: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^\s*\d+(?:[_\s.-]+\d{4,8})?[_\s.-]+").unwrap());
static STRIP_DATE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b\d{2}[./-]\d{2}[./-]\d{2,4}\b|\b\d{6,8}\b").unwrap());
static COMMENT_PLACE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r"(?imu)(?:насел[её]нн?\w*\s+пункт|пос[её]лок|деревня|село|город|адрес|местоположение|участок(?:\s+работ)?)\s*[:=-]\s*([^\n;]+)",
    )
    .unwrap()
});

#[derive(Clone, Debug)]
pub(crate) struct MapRegion {
    pub left: f64,
    pub top: f64,
    pub right: f64,
    pub bottom: f64,
    pub center_lat: f64,
    pub center_lng: f64,
}

impl MapRegion {
    /// Canonical bounding box for Saint Petersburg and Leningrad Oblast (ЛО).
    pub(crate) fn leningrad_oblast() -> Self {
        Self {
            left: LO_LEFT,
            top: LO_TOP,
            right: LO_RIGHT,
            bottom: LO_BOTTOM,
            center_lat: LO_CENTER_LAT,
            center_lng: LO_CENTER_LNG,
        }
    }

    /// Always stays strictly within Saint Petersburg and Leningrad Oblast (ЛО),
    /// while centering distance-ranking on the median of existing in-region wells
    /// so stray outlier points elsewhere can never widen or poison the search area.
    pub(crate) fn from_points(points: &[Point]) -> Self {
        let mut region = Self::leningrad_oblast();
        let mut lats: Vec<f64> = Vec::new();
        let mut lngs: Vec<f64> = Vec::new();
        for p in points {
            if p.lat.is_finite()
                && p.lng.is_finite()
                && (p.lat.abs() > 0.001 || p.lng.abs() > 0.001)
                && region.contains(p.lat, p.lng)
            {
                lats.push(p.lat);
                lngs.push(p.lng);
            }
        }
        if !lats.is_empty() {
            region.center_lat = median(&mut lats);
            region.center_lng = median(&mut lngs);
        }
        region
    }

    fn viewbox(&self) -> String {
        format!(
            "{:.4},{:.4},{:.4},{:.4}",
            self.left, self.top, self.right, self.bottom
        )
    }

    pub(crate) fn contains(&self, lat: f64, lng: f64) -> bool {
        lat >= self.bottom && lat <= self.top && lng >= self.left && lng <= self.right
    }

    fn dist_sq(&self, lat: f64, lng: f64) -> f64 {
        let dlat = lat - self.center_lat;
        let dlng = (lng - self.center_lng) * self.center_lat.to_radians().cos();
        dlat * dlat + dlng * dlng
    }
}

fn median(values: &mut [f64]) -> f64 {
    values.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let mid = values.len() / 2;
    if values.len() % 2 == 1 {
        values[mid]
    } else {
        (values[mid - 1] + values[mid]) / 2.0
    }
}

/// Returns true when the source text explicitly contains numbers matching both `lat` and `lng`.
pub(crate) fn prompt_mentions_coords(text: &str, lat: f64, lng: f64) -> bool {
    let nums: Vec<f64> = SIGNED_NUMBER
        .find_iter(text)
        .filter_map(|m| m.as_str().replace(',', ".").parse::<f64>().ok())
        .filter(|n| n.is_finite())
        .collect();
    for (i, a) in nums.iter().enumerate() {
        if (a - lat).abs() <= 0.02 {
            for (j, b) in nums.iter().enumerate() {
                if i != j && (b - lng).abs() <= 0.02 {
                    return true;
                }
            }
        }
    }
    false
}

#[derive(Clone, Debug)]
pub(crate) struct GeocodeHit {
    pub lat: f64,
    pub lng: f64,
    pub display_name: String,
}

#[derive(Clone, Debug)]
pub(crate) struct GeocodeOutcome {
    pub query: String,
    pub best: GeocodeHit,
    pub alternatives: Vec<GeocodeHit>,
}

impl GeocodeOutcome {
    pub(crate) fn review_note(&self) -> String {
        let mut note = format!(
            "Координаты определены приблизительно по названию «{}» ({}). Проверьте перед сохранением.",
            self.query, self.best.display_name
        );
        if !self.alternatives.is_empty() {
            let alts: Vec<String> = self
                .alternatives
                .iter()
                .map(|a| format!("{} ({:.6}, {:.6})", a.display_name, a.lat, a.lng))
                .collect();
            note.push_str(" Другие варианты: ");
            note.push_str(&alts.join("; "));
            note.push('.');
        }
        note
    }
}

#[derive(Deserialize, Default)]
struct NominatimAddress {
    #[serde(default)]
    country_code: String,
    #[serde(default)]
    state: String,
    #[serde(default)]
    city: String,
}

#[derive(Deserialize)]
struct NominatimItem {
    lat: String,
    lon: String,
    #[serde(default)]
    display_name: String,
    #[serde(default)]
    category: String,
    #[serde(default, rename = "class")]
    class_name: String,
    #[serde(default)]
    address: Option<NominatimAddress>,
}

fn is_lo_or_spb_text(text: &str) -> bool {
    let lower = text.to_lowercase();
    lower.contains("ленинградск")
        || lower.contains("санкт-петербург")
        || lower.contains("leningrad")
        || lower.contains("saint petersburg")
        || lower.contains("st. petersburg")
}

fn is_allowed_in_lo(item: &NominatimItem) -> bool {
    if let Some(addr) = item.address.as_ref() {
        let cc = addr.country_code.trim().to_lowercase();
        if !cc.is_empty() && cc != "ru" {
            return false;
        }
        let state = addr.state.trim();
        if !state.is_empty() {
            return is_lo_or_spb_text(state);
        }
        let city = addr.city.trim();
        if !city.is_empty() && is_lo_or_spb_text(city) {
            return true;
        }
    }
    let display = item.display_name.trim();
    if display.is_empty() {
        return true;
    }
    if is_lo_or_spb_text(display) {
        return true;
    }
    let lower = display.to_lowercase();
    let other_region_markers = [
        "область",
        "вобласць",
        "республика",
        "рэспубліка",
        "край",
        "автономный округ",
        "беларусь",
        "belarus",
        "москва",
        "moscow",
        "finland",
        "suomi",
        "estonia",
        "eesti",
        "latvia",
        "latvija",
    ];
    !other_region_markers.iter().any(|m| lower.contains(m))
}

pub(crate) struct Geocoder {
    base_url: Option<String>,
    client: reqwest::Client,
}

impl Geocoder {
    pub(crate) fn from_env() -> Self {
        let raw =
            std::env::var("MAP_GEOCODER_URL").unwrap_or_else(|_| DEFAULT_GEOCODER_URL.to_string());
        let trimmed = raw.trim();
        let base_url = if trimmed.is_empty()
            || trimmed.eq_ignore_ascii_case("off")
            || trimmed.eq_ignore_ascii_case("none")
            || trimmed.eq_ignore_ascii_case("disabled")
        {
            None
        } else {
            Some(trimmed.to_string())
        };
        Self::new(base_url)
    }

    #[cfg(test)]
    pub(crate) fn disabled() -> Self {
        Self::new(None)
    }

    #[cfg(test)]
    pub(crate) fn for_test(base_url: String) -> Self {
        Self::new(Some(base_url))
    }

    fn new(base_url: Option<String>) -> Self {
        let user_agent = format!(
            "IntaractMapServer/{} (+https://github.com/ABOKADO228/Intaract_map)",
            env!("CARGO_PKG_VERSION")
        );
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs(5))
            .redirect(reqwest::redirect::Policy::none())
            .user_agent(user_agent)
            .build()
            .expect("Geocoder HTTP client initialization");
        Self { base_url, client }
    }

    pub(crate) fn is_enabled(&self) -> bool {
        self.base_url.is_some()
    }

    pub(crate) async fn lookup(
        &self,
        queries: &[String],
        region: Option<&MapRegion>,
    ) -> Option<GeocodeOutcome> {
        let base = self.base_url.as_deref()?;
        let url = reqwest::Url::parse(base).ok()?;
        if url.scheme() != "https"
            && !(url.scheme() == "http"
                && matches!(url.host_str(), Some("localhost" | "127.0.0.1" | "[::1]")))
        {
            return None;
        }
        let effective = region.cloned().unwrap_or_else(MapRegion::leningrad_oblast);
        let mut attempted = HashSet::new();
        for query in queries {
            let trimmed = query.trim();
            if trimmed.chars().count() < 2 {
                continue;
            }
            let mut variants = vec![trimmed.to_string()];
            if !is_lo_or_spb_text(trimmed) {
                variants.push(format!("{trimmed}, Ленинградская область"));
                variants.push(format!("{trimmed}, Санкт-Петербург"));
            }
            for variant in variants {
                if !attempted.insert(variant.to_lowercase()) {
                    continue;
                }
                if let Some(outcome) = self.query_once(base, &variant, trimmed, &effective).await {
                    return Some(outcome);
                }
            }
        }
        None
    }

    async fn query_once(
        &self,
        base: &str,
        search_query: &str,
        label_query: &str,
        region: &MapRegion,
    ) -> Option<GeocodeOutcome> {
        let params = vec![
            ("q", search_query.to_string()),
            ("format", "jsonv2".to_string()),
            ("limit", "10".to_string()),
            ("accept-language", "ru".to_string()),
            ("countrycodes", "ru".to_string()),
            ("addressdetails", "1".to_string()),
            ("viewbox", region.viewbox()),
            ("bounded", "1".to_string()),
        ];
        let response = self.client.get(base).query(&params).send().await.ok()?;
        if !response.status().is_success() {
            return None;
        }
        let body = response.bytes().await.ok()?;
        if body.len() > 256 * 1024 {
            return None;
        }
        let items: Vec<NominatimItem> = serde_json::from_slice(&body).ok()?;
        let mut scored: Vec<(i32, f64, GeocodeHit)> = Vec::new();
        for item in items {
            let Ok(lat) = item.lat.parse::<f64>() else {
                continue;
            };
            let Ok(lng) = item.lon.parse::<f64>() else {
                continue;
            };
            if !lat.is_finite()
                || !lng.is_finite()
                || !(-90.0..=90.0).contains(&lat)
                || !(-180.0..=180.0).contains(&lng)
            {
                continue;
            }
            // Hard restriction: never accept coordinates outside Saint Petersburg / Leningrad Oblast.
            if !region.contains(lat, lng) || !is_allowed_in_lo(&item) {
                continue;
            }
            let cat = if item.category.is_empty() {
                item.class_name.as_str()
            } else {
                item.category.as_str()
            };
            let priority = match cat {
                "place" | "boundary" | "landuse" => 3,
                "highway" => 2,
                _ => 1,
            };
            let metric = region.dist_sq(lat, lng);
            let display_name = if item.display_name.trim().is_empty() {
                label_query.to_string()
            } else {
                shorten_display_name(&item.display_name)
            };
            scored.push((
                priority,
                metric,
                GeocodeHit {
                    lat: round6(lat),
                    lng: round6(lng),
                    display_name,
                },
            ));
        }
        if scored.is_empty() {
            return None;
        }
        scored.sort_by(|a, b| {
            b.0.cmp(&a.0)
                .then_with(|| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal))
        });
        let best = scored[0].2.clone();
        let mut alternatives = Vec::new();
        for (_, _, hit) in scored.into_iter().skip(1) {
            if alternatives.len() >= 2 {
                break;
            }
            // Only list alternatives that are genuinely distinct locations (~> 1 km apart).
            let far_enough = std::iter::once(&best)
                .chain(alternatives.iter())
                .all(|prev| (hit.lat - prev.lat).abs() > 0.01 || (hit.lng - prev.lng).abs() > 0.01);
            if far_enough {
                alternatives.push(hit);
            }
        }
        Some(GeocodeOutcome {
            query: label_query.to_string(),
            best,
            alternatives,
        })
    }
}

fn round6(value: f64) -> f64 {
    (value * 1_000_000.0).round() / 1_000_000.0
}

fn shorten_display_name(raw: &str) -> String {
    let parts: Vec<&str> = raw
        .split(',')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect();
    if parts.len() <= 4 {
        parts.join(", ")
    } else {
        parts[..4].join(", ")
    }
}

fn clean_place_text(raw: &str) -> String {
    let without_ext = raw
        .rsplit_once('.')
        .filter(|(_, ext)| ext.eq_ignore_ascii_case("car"))
        .map(|(stem, _)| stem)
        .unwrap_or(raw);
    let step = STRIP_BOREHOLE.replace_all(without_ext, " ");
    let step = STRIP_TRAILING_RUN.replace_all(&step, " ");
    let step = STRIP_LEADING_NUMS.replace_all(&step, " ");
    let step = STRIP_DATE.replace_all(&step, " ");
    let normalized = step.replace(['_', ';', '|'], " ");
    normalized
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .trim_matches(|c: char| !c.is_alphanumeric())
        .to_string()
}

fn has_letters(s: &str) -> bool {
    s.chars().filter(|c| c.is_alphabetic()).count() >= 2
}

pub(crate) fn extract_place_queries(
    name: Option<&str>,
    comments: Option<&str>,
    source_filename: Option<&str>,
) -> Vec<String> {
    let mut queries = Vec::new();
    let mut seen = HashSet::new();
    let mut push = |candidate: String| {
        let trimmed = candidate.trim().to_string();
        if trimmed.len() <= 160 && has_letters(&trimmed) && seen.insert(trimmed.to_lowercase()) {
            queries.push(trimmed);
        }
    };

    if let Some(name) = name {
        let full = clean_place_text(name);
        push(full.clone());
        // If comma-separated (e.g. "пос. Васкелово, ул. Лесная 5"), also try first segment.
        if let Some((first, _)) = full.split_once(',') {
            push(first.trim().to_string());
        }
        // If dot-separated filename-like name (e.g. "2048.Копорье.коля.10к.с."), try first alphabetic segment.
        for seg in name.split(['.', ',']) {
            let c = clean_place_text(seg);
            if has_letters(&c) && c.chars().count() >= 3 {
                push(c);
                break;
            }
        }
    }

    if let Some(comments) = comments {
        for caps in COMMENT_PLACE.captures_iter(comments) {
            if let Some(m) = caps.get(1) {
                let c = clean_place_text(m.as_str());
                push(c);
            }
        }
    }

    if let Some(filename) = source_filename {
        let stem = filename
            .rsplit_once('.')
            .map(|(s, _)| s)
            .unwrap_or(filename);
        let full = clean_place_text(stem);
        push(full);
        for seg in stem.split(['.', '_', '-']) {
            let c = clean_place_text(seg);
            if has_letters(&c) && c.chars().count() >= 3 {
                push(c);
                break;
            }
        }
    }

    queries.truncate(3);
    queries
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{Router, extract::Query, routing::get};
    use serde_json::json;
    use std::collections::HashMap;

    #[test]
    fn extracts_settlement_names_from_real_borehole_names_and_files() {
        let q1 = extract_place_queries(
            Some("пос. Лужки, скв. 007"),
            None,
            Some("007_060416_лужки_01п.car"),
        );
        assert!(
            q1.iter().any(|s| s.to_lowercase().contains("лужки")),
            "{q1:?}"
        );

        let q2 = extract_place_queries(None, None, Some("007_060416_лужки_01п.car"));
        assert!(
            q2.iter()
                .any(|s| s.eq_ignore_ascii_case("лужки") || s.to_lowercase() == "лужки"),
            "{q2:?}"
        );

        let q3 = extract_place_queries(Some("2048.Копорье.коля.10к.с."), None, None);
        assert!(q3.iter().any(|s| s == "Копорье"), "{q3:?}");
    }

    #[tokio::test]
    async fn geocoder_prefers_in_region_hit_and_lists_distinct_alternatives() {
        let app = Router::new().route(
            "/search",
            get(|Query(params): Query<HashMap<String, String>>| async move {
                assert_eq!(params.get("q").map(String::as_str), Some("Лужки"));
                axum::Json(json!([
                    {
                        "lat": "55.800000",
                        "lon": "37.600000",
                        "category": "place",
                        "display_name": "Лужки, Московская область, Россия",
                        "importance": 0.9
                    },
                    {
                        "lat": "59.048462",
                        "lon": "30.104521",
                        "category": "place",
                        "display_name": "Лужки, Мшинское, Лужский район, Ленинградская область, Россия",
                        "importance": 0.4
                    },
                    {
                        "lat": "60.415000",
                        "lon": "28.912000",
                        "category": "place",
                        "display_name": "Лужки, Выборгский район, Ленинградская область, Россия",
                        "importance": 0.3
                    }
                ]))
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let task = tokio::spawn(async move {
            axum::serve(listener, app).await.unwrap();
        });

        let region = MapRegion::from_points(&[Point {
            id: "1".into(),
            lat: 59.45,
            lng: 29.28,
            name: Some("Рекково".into()),
            deep: None,
            filters: None,
            debit: None,
            comments: None,
            color: "#4361ee".into(),
            file_name: String::new(),
            file_names: vec![],
        }]);

        let geocoder = Geocoder::for_test(format!("http://{addr}/search"));
        let outcome = geocoder
            .lookup(&["Лужки".into()], Some(&region))
            .await
            .unwrap();
        assert_eq!(outcome.best.lat, 59.048462);
        assert_eq!(outcome.best.lng, 30.104521);
        assert!(outcome.best.display_name.contains("Лужский район"));
        assert!(!outcome.alternatives.is_empty());
        assert!(outcome.review_note().contains("Другие варианты:"));

        task.abort();
    }

    #[tokio::test]
    async fn geocoder_rejects_hits_outside_spb_and_leningrad_oblast() {
        let app = Router::new().route(
            "/search",
            get(|Query(params): Query<HashMap<String, String>>| async move {
                assert_eq!(params.get("bounded").map(String::as_str), Some("1"));
                assert_eq!(params.get("countrycodes").map(String::as_str), Some("ru"));
                axum::Json(json!([
                    {
                        "lat": "53.900000",
                        "lon": "30.330000",
                        "category": "place",
                        "display_name": "Надежда, Могилёвская область, Беларусь",
                        "address": { "country_code": "by", "state": "Могилёвская область" }
                    },
                    {
                        "lat": "58.525000",
                        "lon": "31.275000",
                        "category": "place",
                        "display_name": "Надежда, Новгородский район, Новгородская область, Россия",
                        "address": { "country_code": "ru", "state": "Новгородская область" }
                    },
                    {
                        "lat": "55.750000",
                        "lon": "37.620000",
                        "category": "place",
                        "display_name": "Надежда, Московская область, Россия",
                        "address": { "country_code": "ru", "state": "Московская область" }
                    }
                ]))
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let task = tokio::spawn(async move {
            axum::serve(listener, app).await.unwrap();
        });

        let geocoder = Geocoder::for_test(format!("http://{addr}/search"));
        let outcome = geocoder.lookup(&["Надежда".into()], None).await;
        assert!(outcome.is_none(), "Out-of-LO hits must be rejected");
        task.abort();
    }

    #[tokio::test]
    async fn geocoder_retries_with_leningrad_oblast_suffix_and_stays_bounded() {
        let app = Router::new().route(
            "/search",
            get(|Query(params): Query<HashMap<String, String>>| async move {
                assert_eq!(params.get("bounded").map(String::as_str), Some("1"));
                let q = params.get("q").map(String::as_str).unwrap_or("");
                if q == "Надежда, Ленинградская область" {
                    axum::Json(json!([
                        {
                            "lat": "59.812345",
                            "lon": "30.512345",
                            "category": "landuse",
                            "display_name": "СНТ Надежда, Всеволожский район, Ленинградская область, Россия",
                            "address": { "country_code": "ru", "state": "Ленинградская область" }
                        }
                    ]))
                } else {
                    axum::Json(json!([]))
                }
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let task = tokio::spawn(async move {
            axum::serve(listener, app).await.unwrap();
        });

        let geocoder = Geocoder::for_test(format!("http://{addr}/search"));
        let outcome = geocoder.lookup(&["Надежда".into()], None).await.unwrap();
        assert_eq!(outcome.best.lat, 59.812345);
        assert_eq!(outcome.best.lng, 30.512345);
        assert_eq!(outcome.query, "Надежда");
        task.abort();
    }

    #[test]
    fn map_region_is_immune_to_stray_outliers_outside_lo() {
        let make = |id: &str, lat: f64, lng: f64| Point {
            id: id.into(),
            lat,
            lng,
            name: None,
            deep: None,
            filters: None,
            debit: None,
            comments: None,
            color: "#4361ee".into(),
            file_name: String::new(),
            file_names: vec![],
        };
        let region = MapRegion::from_points(&[
            make("1", 59.90, 30.30),
            make("2", 59.95, 30.35),
            make("3", 60.00, 30.40),
            // Stray points in Belarus, Kursk, Moscow:
            make("bad1", 53.90, 30.33),
            make("bad2", 51.73, 36.19),
            make("bad3", 55.75, 37.62),
        ]);
        assert_eq!(region.bottom, LO_BOTTOM);
        assert_eq!(region.top, LO_TOP);
        assert_eq!(region.left, LO_LEFT);
        assert_eq!(region.right, LO_RIGHT);
        assert!((region.center_lat - 59.95).abs() < 1e-6);
        assert!((region.center_lng - 30.35).abs() < 1e-6);
        assert!(!region.contains(53.90, 30.33));
        assert!(!region.contains(55.75, 37.62));
    }

    #[test]
    fn prompt_mentions_coords_detects_explicit_coordinates_only() {
        assert!(!prompt_mentions_coords(
            "Добавь скважину Надежда глубина 171.96",
            53.90,
            30.33
        ));
        assert!(prompt_mentions_coords(
            "Добавь точку 55.7558, 37.6173 Москва",
            55.7558,
            37.6173
        ));
        assert!(prompt_mentions_coords(
            "Координаты: 59,9300 и 30,3400",
            59.93,
            30.34
        ));
    }
}
