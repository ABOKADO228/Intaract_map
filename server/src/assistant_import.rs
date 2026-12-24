//! File proposals are read-only; explicit decisions are committed together with attachments.
use crate::{
    AppState, Point, digest,
    entities::{file, point, sync_receipt},
    error::{ApiError, Result, bad},
};
use axum::{Extension, Json, extract::State, http::StatusCode};
use base64::{Engine, engine::general_purpose::STANDARD};
use sea_orm::{ActiveModelTrait, EntityTrait, IsolationLevel, QuerySelect, Set, TransactionTrait};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, HashSet},
    sync::Arc,
};
mod archives;
mod measurements;
use archives::unpack;

const MAX_BYTES: usize = 24 * 1024 * 1024;
const MAX_ROWS: usize = 100;

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Upload {
    name: String,
    data: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct PreviewInput {
    files: Vec<Upload>,
    #[serde(default)]
    prompt: String,
    api_key: Option<String>,
    model: Option<String>,
}
#[derive(Clone, Deserialize, Serialize)]
pub(crate) struct Row {
    source: String,
    point: Value,
    files: Vec<String>,
    matches: Vec<Point>,
    previous: Vec<String>,
    issues: Vec<String>,
    action: String,
    target: String,
}
#[derive(Deserialize, Serialize)]
pub(crate) struct Plan {
    id: String,
    rows: Vec<Row>,
    files: BTreeMap<String, Upload>,
    file_versions: BTreeMap<String, Option<String>>,
    warnings: Vec<String>,
}
fn conflict(message: &str) -> ApiError {
    ApiError(StatusCode::CONFLICT, message.into())
}
fn decode(data: &str) -> Result<Vec<u8>> {
    if data.len() > MAX_BYTES * 4 / 3 + 4 {
        return Err(bad("Файлы: не более 24 MiB."));
    }
    STANDARD
        .decode(data)
        .map_err(|_| bad("Некорректное содержимое файла (base64)."))
}
fn basename(path: &str) -> &str {
    path.rsplit('/').next().unwrap_or(path)
}
fn suffix(path: &str) -> String {
    path.rsplit('.').next().unwrap_or("").to_lowercase()
}

fn text(data: &[u8]) -> String {
    if let Ok(value) = std::str::from_utf8(data) {
        return value.trim_start_matches('\u{feff}').replace('\0', "\n");
    }
    let score = |s: &str| {
        let s = s.to_lowercase();
        [
            "участок",
            "скв",
            "широт",
            "долгот",
            "глубин",
            "коорд",
            "посёлок",
            "поселок",
            "деревня",
            "адрес",
            "фильтр",
            "дебит",
            "примечан",
            "назван",
            "положен",
        ]
        .iter()
        .filter(|w| s.contains(**w))
        .count()
    };
    [
        encoding_rs::WINDOWS_1251,
        encoding_rs::IBM866,
        encoding_rs::X_MAC_CYRILLIC,
    ]
    .into_iter()
    .map(|enc| enc.decode(data).0.replace('\0', "\n"))
    .max_by_key(|s| score(s))
    .unwrap_or_default()
}
async fn ai_rows(
    ai: &crate::assistant::Assistant,
    path: &str,
    content: &str,
    input: &PreviewInput,
    deadline: tokio::time::Instant,
) -> Result<(String, Vec<Value>)> {
    if content.len() > 48000 {
        return Err(bad(&format!(
            "Сводка {} слишком большая для ИИ (до 48000 байт). Разделите данные.",
            basename(path)
        )));
    }
    let prompt = format!(
        "Разбери файл {}. Уточнение пользователя: {}\nДАННЫЕ ФАЙЛА:\n{}",
        basename(path),
        input.prompt,
        content
    );
    let result = tokio::time::timeout_at(
        deadline,
        ai.extract_file(prompt, input.api_key.clone(), input.model.clone()),
    )
    .await
    .map_err(|_| {
        ApiError(
            StatusCode::GATEWAY_TIMEOUT,
            "Время ИИ-разбора истекло. Повторите запрос или выберите меньше файлов.".into(),
        )
    })??;
    if result.1.is_empty() {
        return Err(bad(&format!(
            "ИИ не предложил точки для {}. {}",
            basename(path),
            result.0
        )));
    }
    Ok(result)
}

fn name_equal(a: &Value, b: &Point) -> bool {
    let name = a["name"].as_str().unwrap_or("").trim().to_lowercase();
    !name.is_empty() && name == b.name.as_deref().unwrap_or("").trim().to_lowercase()
}
fn similar(a: &Value, b: &Point) -> bool {
    a["id"].as_str() == Some(&b.id)
        || name_equal(a, b)
        || a["lat"]
            .as_f64()
            .zip(a["lng"].as_f64())
            .is_some_and(|(lat, lng)| {
                (lat - b.lat).abs() <= 0.00001 && (lng - b.lng).abs() <= 0.00001
            })
}
fn add_row(
    plan: &mut Plan,
    source: String,
    mut point: Value,
    files: Vec<String>,
    issues: Vec<String>,
) -> Result<()> {
    if plan.rows.len() >= MAX_ROWS {
        return Err(bad("За один импорт не более 100 точек."));
    }
    if !point.is_object() {
        return Err(bad("Запись точки должна быть объектом."));
    }
    if point["id"].as_str().is_none_or(str::is_empty) {
        point["id"] = json!(uuid::Uuid::new_v4().to_string());
    }
    point["fileName"] = json!("");
    point["fileNames"] = json!([]);
    // Imported IDs are retained for matching; a separate row ID is always unique.
    plan.rows.push(Row {
        source,
        point,
        files,
        matches: vec![],
        previous: vec![],
        issues,
        action: String::new(),
        target: String::new(),
    });
    Ok(())
}

pub(crate) async fn preview(
    State(state): State<AppState>,
    Extension(ai): Extension<Arc<crate::assistant::Assistant>>,
    Json(input): Json<PreviewInput>,
) -> Result<Json<Plan>> {
    let deadline = tokio::time::Instant::now() + std::time::Duration::from_secs(60);
    if input.prompt.len() > 16000 {
        return Err(bad("Уточнение до 16000 байт."));
    }
    if input
        .api_key
        .as_deref()
        .is_none_or(|key| key.trim().is_empty())
    {
        return Err(bad(
            "Добавьте API-ключ ИИ в настройках помощника для обработки сводки файла.",
        ));
    }
    let (entries, summaries) = tokio::task::spawn_blocking({
        let files = input.files.clone();
        move || -> Result<_> {
            let entries = unpack(files)?;
            let summaries: BTreeMap<_, _> = entries
                .iter()
                .filter(|(path, _)| matches!(suffix(path).as_str(), "car" | "gis" | "las"))
                .map(|(path, data)| {
                    (
                        path.clone(),
                        measurements::summarize(&text(data), suffix(path) == "las"),
                    )
                })
                .collect();
            Ok((entries, summaries))
        }
    })
    .await
    .map_err(|_| bad("Не удалось прочитать файлы."))??;
    let mut plan = Plan {
        id: uuid::Uuid::new_v4().to_string(),
        rows: vec![],
        files: BTreeMap::new(),
        file_versions: BTreeMap::new(),
        warnings: vec![],
    };
    let mut used = HashSet::new();
    // Structured archives are read first; their attachments must not become extra points.
    for (path, data) in &entries {
        let raw = match suffix(path).as_str() {
            "gddf" => {
                let value: Value =
                    serde_json::from_slice(data).map_err(|_| bad("Повреждённый GDDF."))?;
                if value["format"] != "GDDF" || value["version"] != 1 {
                    return Err(bad("Поддерживается GDDF v1."));
                }
                value["points"]
                    .as_array()
                    .cloned()
                    .ok_or_else(|| bad("В GDDF нет списка точек."))?
            }
            "db" if basename(path) == "data.db" => {
                let temp =
                    tempfile::tempdir().map_err(|_| bad("Не удалось открыть временную базу."))?;
                let db_path = temp.path().join("data.db");
                std::fs::write(&db_path, data)
                    .map_err(|_| bad("Не удалось открыть временную базу."))?;
                let db = crate::legacy::legacy_db(&db_path)
                    .await
                    .map_err(|_| bad("Повреждённый data.db."))?;
                let result = crate::legacy::read_points(&db).await;
                db.close().await?;
                result
                    .map_err(|_| bad("Не удалось прочитать точки data.db."))?
                    .into_iter()
                    .map(|p| json!(p))
                    .collect()
            }
            _ => continue,
        };
        let parent = path.rsplit_once('/').unwrap().0;
        for mut p in raw {
            let fields: serde_json::Map<String, Value> =
                ["lat", "lng", "name", "deep", "filters", "debit", "comments"]
                    .into_iter()
                    .map(|field| (field.into(), p[field].clone()))
                    .collect();
            let (_, extracted) = ai_rows(
                &ai,
                path,
                &Value::Object(fields).to_string(),
                &input,
                deadline,
            )
            .await?;
            if extracted.len() != 1 {
                return Err(bad(
                    "ИИ должен вернуть одну точку для записи резервной копии.",
                ));
            }
            if !p.is_object() {
                p = json!({});
            }
            for field in ["lat", "lng", "name", "deep", "filters", "debit", "comments"] {
                p[field] = extracted[0][field].clone();
            }
            let mut issues = vec![];
            let mut names: Vec<String> = p["fileNames"]
                .as_array()
                .map(|a| {
                    a.iter()
                        .filter_map(|v| v.as_str().map(str::to_string))
                        .collect()
                })
                .unwrap_or_default();
            if let Some(name) = p["fileName"].as_str().filter(|s| !s.is_empty()) {
                names.push(name.into());
            }
            names.sort();
            names.dedup();
            let mut files = vec![];
            for name in names {
                crate::validate_name(&name)?;
                let key = format!("{parent}/files/{name}");
                if entries.contains_key(&key) {
                    used.insert(key.clone());
                    files.push(key);
                } else {
                    issues.push(format!("Отсутствует вложение: {name}. Выберите пропуск или подтвердите импорт без него."));
                }
            }
            // A malformed coordinate stays editable; it is never replaced with a map centre.
            if serde_json::from_value::<Point>(p.clone())
                .and_then(|mut p| p.normalize().map(|_| p).map_err(serde::de::Error::custom))
                .is_err()
            {
                issues.push("Проверьте поля и координаты точки.".into());
                if !p.is_object() {
                    p = json!({"name":"Некорректная запись"});
                }
            }
            add_row(&mut plan, path.clone(), p, files, issues)?;
        }
    }
    let region = if ai.geocoder().is_enabled() {
        let existing: Vec<Point> = point::Entity::find()
            .all(&state.db)
            .await?
            .into_iter()
            .map(Point::from)
            .collect();
        crate::geocoder::MapRegion::from_points(&existing)
    } else {
        None
    };
    let mut geocode_cache: std::collections::HashMap<
        String,
        Option<crate::geocoder::GeocodeOutcome>,
    > = std::collections::HashMap::new();
    let mut geocode_lookups = 0usize;
    for path in entries.keys() {
        if used.contains(path) {
            continue;
        }
        if matches!(suffix(path).as_str(), "car" | "gis" | "las") {
            let summary = &summaries[path];
            for warning in &summary.warnings {
                plan.warnings.push(format!("{}: {warning}", basename(path)));
            }
            let (answer, extracted) =
                ai_rows(&ai, path, &summary.content, &input, deadline).await?;
            for mut p in extracted {
                let mut issues = vec![];
                if p["lat"].as_f64().is_none() || p["lng"].as_f64().is_none() {
                    let mut geocoded = None;
                    if ai.geocoder().is_enabled() {
                        let queries = crate::geocoder::extract_place_queries(
                            p["name"].as_str(),
                            p["comments"].as_str(),
                            Some(basename(path)),
                        );
                        if let Some(cache_key) = queries.first().map(|s| s.to_lowercase()) {
                            if let Some(cached) = geocode_cache.get(&cache_key) {
                                geocoded = cached.clone();
                            } else if geocode_lookups < 10 {
                                geocode_lookups += 1;
                                let outcome = ai.geocoder().lookup(&queries, region.as_ref()).await;
                                geocode_cache.insert(cache_key, outcome.clone());
                                geocoded = outcome;
                            }
                        }
                    }
                    if let Some(outcome) = geocoded {
                        p["lat"] = json!(outcome.best.lat);
                        p["lng"] = json!(outcome.best.lng);
                        issues.push(outcome.review_note());
                    } else {
                        issues.push(format!("Не найдены полные координаты WGS84. {answer}"));
                    }
                }
                add_row(&mut plan, path.clone(), p, vec![path.clone()], issues)?;
            }
            used.insert(path.clone());
        } else if !matches!(suffix(path).as_str(), "gddf" | "db")
            && basename(path) != "manifest.json"
        {
            plan.warnings.push(format!("Не обработан файл: {path}. Поддерживаются CAR, GIS, LAS, GDDF и архивы ZIP/RAR/7Z с ними или data.db + files/."));
        }
    }
    if plan.rows.is_empty() {
        return Err(bad(
            "Точки не найдены. Загрузите CAR/GIS/LAS/GDDF или архив ZIP/RAR/7Z с замерами либо data.db + files/.",
        ));
    }
    for key in used {
        let data = &entries[&key];
        plan.files.insert(
            key.clone(),
            Upload {
                name: basename(&key).into(),
                data: STANDARD.encode(data),
            },
        );
    }
    annotate(&state, &mut plan, &entries).await?;
    Ok(Json(plan))
}

async fn annotate(
    state: &AppState,
    plan: &mut Plan,
    entries: &BTreeMap<String, Vec<u8>>,
) -> Result<()> {
    plan.file_versions.clear();
    let existing: Vec<Point> = point::Entity::find()
        .all(&state.db)
        .await?
        .into_iter()
        .map(Point::from)
        .collect();
    let stored_files: Vec<(String, String)> = file::Entity::find()
        .select_only()
        .columns([file::Column::Name, file::Column::Sha256])
        .into_tuple()
        .all(&state.db)
        .await?;
    let mut upload_names: BTreeMap<String, HashSet<String>> = BTreeMap::new();
    for (key, upload) in &plan.files {
        upload_names
            .entry(upload.name.clone())
            .or_default()
            .insert(digest(&entries[key]));
    }
    let mut previous: Vec<(String, Value, Vec<String>)> = vec![];
    for (index, row) in plan.rows.iter_mut().enumerate() {
        row.target.clear();
        if row.action != "skip" {
            row.action.clear();
        }
        row.issues.retain(|s| !s.starts_with("Имя вложения"));
        if serde_json::from_value::<Point>(row.point.clone())
            .is_ok_and(|mut p| p.normalize().is_ok())
        {
            row.issues.retain(|s| {
                !s.starts_with("Не найдены")
                    && !s.starts_with("В файле несколько")
                    && !s.starts_with("Проверьте поля")
            });
        }
        let hashes: HashSet<_> = row.files.iter().map(|key| digest(&entries[key])).collect();
        let same_files: HashSet<_> = stored_files
            .iter()
            .filter(|(_, sha)| hashes.contains(sha))
            .map(|(name, _)| name.as_str())
            .collect();
        row.matches = existing
            .iter()
            .filter(|p| {
                similar(&row.point, p)
                    || p.file_names.iter().any(|n| same_files.contains(n.as_str()))
            })
            .cloned()
            .collect();
        row.previous = previous
            .iter()
            .filter(|(_, p, files)| {
                let same_name = row.point["name"].as_str().is_some_and(|s| {
                    !s.trim().is_empty()
                        && p["name"]
                            .as_str()
                            .is_some_and(|t| s.trim().to_lowercase() == t.trim().to_lowercase())
                });
                let same_coords = row.point["lat"]
                    .as_f64()
                    .zip(row.point["lng"].as_f64())
                    .zip(p["lat"].as_f64().zip(p["lng"].as_f64()))
                    .is_some_and(|((a, b), (c, d))| {
                        (a - c).abs() <= 0.00001 && (b - d).abs() <= 0.00001
                    });
                same_name
                    || same_coords
                    || row.point["id"] == p["id"]
                    || files
                        .iter()
                        .any(|key| hashes.contains(&digest(&entries[key])))
            })
            .map(|(id, _, _)| id.clone())
            .collect();
        for key in &row.files {
            let upload = &plan.files[key];
            crate::validate_name(&upload.name)?;
            let version = stored_files
                .iter()
                .find(|(name, _)| *name == upload.name)
                .map(|(_, sha)| sha.clone());
            if version
                .as_ref()
                .is_some_and(|sha| *sha != digest(&entries[key]))
                || upload_names[&upload.name].len() > 1
            {
                row.issues.push(format!("Имя вложения {} занято другим содержимым. При подтверждении новый файл получит отдельное имя.", upload.name));
            }
            plan.file_versions.insert(upload.name.clone(), version);
        }
        if row.action != "skip"
            && row.issues.is_empty()
            && row.matches.is_empty()
            && row.previous.is_empty()
        {
            row.action = "create".into();
        }
        // Client targets earlier rows by their position, independent of imported IDs.
        previous.push((format!("row:{index}"), row.point.clone(), row.files.clone()));
    }
    Ok(())
}

pub(crate) async fn review(
    State(state): State<AppState>,
    Json(mut plan): Json<Plan>,
) -> Result<Json<Plan>> {
    if plan.rows.is_empty() || plan.rows.len() > MAX_ROWS {
        return Err(bad("Не более 100 точек за импорт."));
    }
    let mut entries = BTreeMap::new();
    let mut total = 0;
    for (key, upload) in &plan.files {
        crate::validate_name(&upload.name)?;
        let data = decode(&upload.data)?;
        total += data.len();
        if total > MAX_BYTES {
            return Err(bad("Вложения: не более 24 MiB."));
        }
        entries.insert(key.clone(), data);
    }
    if plan
        .rows
        .iter()
        .any(|r| r.files.iter().any(|key| !entries.contains_key(key)) || !r.point.is_object())
    {
        return Err(bad("Некорректный план импорта."));
    }
    plan.id = uuid::Uuid::new_v4().to_string();
    annotate(&state, &mut plan, &entries).await?;
    Ok(Json(plan))
}

pub(crate) async fn apply(
    State(state): State<AppState>,
    Json(plan): Json<Plan>,
) -> Result<Json<Value>> {
    if uuid::Uuid::parse_str(&plan.id).is_err()
        || plan.rows.is_empty()
        || plan.rows.len() > MAX_ROWS
    {
        return Err(bad("Некорректный план импорта."));
    }
    // Keep only a fingerprint in the receipt, not another copy of all uploaded bytes.
    let payload = json!({"sha256":digest(serde_json::to_string(&plan).map_err(|_| bad("Некорректный план."))?.as_bytes())});
    let tx = state
        .db
        .begin_with_config(Some(IsolationLevel::Serializable), None)
        .await?;
    let receipt_id = format!("assistant-import:{}", plan.id);
    if let Some(receipt) = sync_receipt::Entity::find_by_id(&receipt_id)
        .one(&tx)
        .await?
    {
        if receipt.payload != payload {
            return Err(conflict("Этот импорт уже выполнен с другими решениями."));
        }
        return Ok(Json(receipt.result));
    }
    let initial: Vec<Point> = point::Entity::find()
        .all(&tx)
        .await?
        .into_iter()
        .map(Point::from)
        .collect();
    let mut bytes = 0;
    let mut decoded = BTreeMap::new();
    for (key, upload) in &plan.files {
        crate::validate_name(&upload.name)?;
        let data = decode(&upload.data)?;
        bytes += data.len();
        if bytes > MAX_BYTES {
            return Err(bad("Вложения: не более 24 MiB."));
        }
        decoded.insert(key.clone(), data);
    }
    let stored_files: Vec<(String, String)> = file::Entity::find()
        .select_only()
        .columns([file::Column::Name, file::Column::Sha256])
        .into_tuple()
        .all(&tx)
        .await?;
    // Check snapshots before any row writes. New duplicates or concurrent edits require a fresh decision.
    for row in plan.rows.iter().filter(|r| r.action != "skip") {
        if !matches!(row.action.as_str(), "create" | "update" | "attach") {
            return Err(bad(
                "Выберите действие для каждой точки: создать, обновить, прикрепить или пропустить.",
            ));
        }
        let hashes: HashSet<_> = row
            .files
            .iter()
            .map(|key| {
                decoded
                    .get(key)
                    .map(|data| digest(data))
                    .ok_or_else(|| bad("Не найдено содержимое вложения."))
            })
            .collect::<Result<_>>()?;
        let same_files: HashSet<_> = stored_files
            .iter()
            .filter(|(_, sha)| hashes.contains(sha))
            .map(|(name, _)| name.as_str())
            .collect();
        let current: Vec<_> = initial
            .iter()
            .filter(|p| {
                similar(&row.point, p)
                    || p.file_names.iter().any(|n| same_files.contains(n.as_str()))
            })
            .collect();
        // Edited coordinates can discover additional matches; old snapshots still protect old targets.
        if current
            .iter()
            .any(|p| !row.matches.iter().any(|old| json!(old) == json!(p)))
            || row
                .matches
                .iter()
                .any(|old| !initial.iter().any(|p| json!(p) == json!(old)))
        {
            return Err(conflict(
                "Точки изменились или найден новый дубль. Повторите разбор файлов и выберите действия заново.",
            ));
        }
        for key in &row.files {
            let upload = &plan.files[key];
            let current = stored_files
                .iter()
                .find(|(name, _)| *name == upload.name)
                .map(|(_, sha)| sha.clone());
            if plan.file_versions.get(&upload.name) != Some(&current) {
                return Err(conflict("Вложения изменились. Повторите разбор файлов."));
            }
        }
    }
    let mut resolved: BTreeMap<String, Point> = BTreeMap::new();
    let mut changed: BTreeMap<String, Point> = BTreeMap::new();
    let mut names: BTreeMap<String, String> = BTreeMap::new();
    let mut created = 0;
    let mut updated = 0;
    let mut attached = 0;
    let mut skipped = 0;
    for (index, row) in plan.rows.iter().enumerate() {
        if row.action == "skip" {
            skipped += 1;
            continue;
        }
        if resolved
            .iter()
            .any(|(id, p)| similar(&row.point, p) && !row.previous.contains(id))
        {
            return Err(conflict(
                "После правок появились новые дубли внутри импорта. Повторите проверку и выберите действия.",
            ));
        }
        let target = if row.action == "create" {
            None
        } else if row.target.starts_with("row:") {
            if !row.previous.contains(&row.target) {
                return Err(bad("Выберите связанную предыдущую точку."));
            }
            Some(resolved.get(&row.target).cloned().ok_or_else(|| {
                bad("Сначала создайте предыдущую точку или выберите другую цель.")
            })?)
        } else {
            let expected = row
                .matches
                .iter()
                .find(|p| p.id == row.target)
                .ok_or_else(|| bad("Выберите существующую точку для обновления или вложения."))?;
            Some(
                point::Entity::find_by_id(&expected.id)
                    .one(&tx)
                    .await?
                    .map(Point::from)
                    .ok_or_else(|| conflict("Точка удалена. Повторите разбор."))?,
            )
        };
        let mut p: Point = if row.action == "attach" {
            target.clone().unwrap()
        } else {
            serde_json::from_value(row.point.clone()).map_err(|_| bad("Укажите название и числовые координаты WGS84 для каждой создаваемой/обновляемой точки."))?
        };
        if let Some(target) = &target {
            p.id = target.id.clone();
            p.file_names = target.file_names.clone();
            p.file_name = target.file_name.clone();
        } else {
            p.id = uuid::Uuid::new_v4().to_string();
            p.file_names.clear();
            p.file_name.clear();
        }
        for key in &row.files {
            let upload = &plan.files[key];
            let data = &decoded[key];
            let sha = digest(data);
            let map_key = format!("{}:{sha}", upload.name);
            let mapped = if let Some(name) = names.get(&map_key) {
                name.clone()
            } else {
                let mut name = upload.name.clone();
                if let Some(old) = file::Entity::find_by_id(&name).one(&tx).await?
                    && old.sha256 != sha
                {
                    let base: String = upload.name.chars().take(70).collect();
                    name = format!("{}_{}", uuid::Uuid::new_v4(), base);
                }
                if file::Entity::find_by_id(&name).one(&tx).await?.is_none() {
                    file::ActiveModel {
                        name: Set(name.clone()),
                        data: Set(data.clone()),
                        sha256: Set(sha),
                    }
                    .insert(&tx)
                    .await?;
                }
                names.insert(map_key, name.clone());
                name
            };
            p.file_names.push(mapped);
        }
        p.normalize()?;
        if target.is_some() {
            p.active().update(&tx).await?;
            if row.action == "attach" {
                attached += 1;
            } else {
                updated += 1;
            }
        } else {
            p.active().insert(&tx).await?;
            created += 1;
        }
        resolved.insert(format!("row:{index}"), p.clone());
        changed.insert(p.id.clone(), p);
    }
    let result = json!({"created":created,"updated":updated,"attached":attached,"skipped":skipped,"points":changed.into_values().collect::<Vec<_>>()});
    sync_receipt::ActiveModel {
        id: Set(receipt_id),
        payload: Set(payload),
        result: Set(result.clone()),
    }
    .insert(&tx)
    .await?;
    tx.commit().await?;
    Ok(Json(result))
}

#[cfg(test)]
#[path = "../tests/api/assistant_import.rs"]
mod tests;
