pub mod entities;
pub mod legacy;

use axum::{
    Json, Router,
    body::Body,
    extract::{DefaultBodyLimit, Path, Request, State},
    http::{StatusCode, header},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use entities::{file, point, tile, tileset};
use sea_orm::{
    ActiveModelTrait, ColumnTrait, DatabaseConnection, DbErr, EntityTrait, IntoActiveModel,
    IsolationLevel, QueryFilter, QueryOrder, QuerySelect, Set, TransactionTrait,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};

#[derive(Clone)]
pub struct AppState {
    pub db: DatabaseConnection,
    pub token: Option<String>,
}

#[derive(Debug)]
pub struct ApiError(pub StatusCode, pub String);
impl std::fmt::Display for ApiError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        self.1.fmt(formatter)
    }
}
impl std::error::Error for ApiError {}
impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (self.0, Json(json!({"error": self.1}))).into_response()
    }
}
impl From<DbErr> for ApiError {
    fn from(error: DbErr) -> Self {
        if matches!(
            error.sql_err(),
            Some(sea_orm::SqlErr::UniqueConstraintViolation(_))
        ) {
            return Self(StatusCode::CONFLICT, "Record already exists".into());
        }
        eprintln!("Database operation failed: {error}");
        Self(
            StatusCode::INTERNAL_SERVER_ERROR,
            "Database operation failed".into(),
        )
    }
}
pub type Result<T> = std::result::Result<T, ApiError>;
fn bad(message: &str) -> ApiError {
    ApiError(StatusCode::BAD_REQUEST, message.into())
}
fn missing() -> ApiError {
    ApiError(StatusCode::NOT_FOUND, "Not found".into())
}
pub fn digest(data: &[u8]) -> String {
    format!("{:x}", Sha256::digest(data))
}
fn new_id() -> String {
    uuid::Uuid::new_v4().to_string()
}
fn default_color() -> String {
    "#4361ee".into()
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Point {
    #[serde(default = "new_id")]
    pub id: String,
    pub lat: f64,
    pub lng: f64,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub deep: Option<String>,
    #[serde(default)]
    pub filters: Option<String>,
    #[serde(default)]
    pub debit: Option<String>,
    #[serde(default)]
    pub comments: Option<String>,
    #[serde(default = "default_color")]
    pub color: String,
    #[serde(default)]
    pub file_name: String,
    #[serde(default)]
    pub file_names: Vec<String>,
}
impl Point {
    pub fn normalize(&mut self) -> Result<()> {
        if self.id.is_empty()
            || self.id.len() > 255
            || !self.lat.is_finite()
            || !self.lng.is_finite()
            || !(-90.0..=90.0).contains(&self.lat)
            || !(-180.0..=180.0).contains(&self.lng)
        {
            return Err(bad("Invalid point id or coordinates"));
        }
        let hex = self.color.strip_prefix('#').unwrap_or("");
        if !matches!(hex.len(), 3 | 6) || !hex.bytes().all(|c| c.is_ascii_hexdigit()) {
            self.color = default_color();
        }
        if !self.file_name.is_empty() && !self.file_names.contains(&self.file_name) {
            self.file_names.insert(0, self.file_name.clone());
        }
        let mut seen = HashSet::new();
        self.file_names
            .retain(|name| !name.is_empty() && seen.insert(name.clone()));
        for name in &self.file_names {
            validate_name(name)?;
        }
        self.file_name = self.file_names.first().cloned().unwrap_or_default();
        Ok(())
    }
    fn identity(&self) -> String {
        format!(
            "{:.7}|{:.7}|{}",
            self.lat,
            self.lng,
            self.name.as_deref().unwrap_or("").trim().to_lowercase()
        )
    }
    pub fn active(&self) -> point::ActiveModel {
        point::ActiveModel {
            id: Set(self.id.clone()),
            lat: Set(self.lat),
            lng: Set(self.lng),
            name: Set(self.name.clone()),
            deep: Set(self.deep.clone()),
            filters: Set(self.filters.clone()),
            debit: Set(self.debit.clone()),
            comments: Set(self.comments.clone()),
            color: Set(self.color.clone()),
            file_names: Set(json!(self.file_names)),
            identity_key: Set(self.identity()),
        }
    }
}
impl From<point::Model> for Point {
    fn from(model: point::Model) -> Self {
        let files: Vec<String> = serde_json::from_value(model.file_names).unwrap_or_default();
        Self {
            id: model.id,
            lat: model.lat,
            lng: model.lng,
            name: model.name,
            deep: model.deep,
            filters: model.filters,
            debit: model.debit,
            comments: model.comments,
            color: model.color,
            file_name: files.first().cloned().unwrap_or_default(),
            file_names: files,
        }
    }
}
fn validate_name(name: &str) -> Result<()> {
    if name.is_empty()
        || name.len() > 255
        || matches!(name, "." | "..")
        || name
            .chars()
            .any(|c| c.is_control() || matches!(c, '/' | '\\' | ':'))
    {
        return Err(bad("Invalid file name"));
    }
    Ok(())
}

pub async fn migrate(db: &DatabaseConnection) -> std::result::Result<(), DbErr> {
    db.get_schema_builder()
        .register(point::Entity)
        .register(file::Entity)
        .register(tile::Entity)
        .register(tileset::Entity)
        .sync(db)
        .await
}

pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/health", get(health))
        .route(
            "/points",
            get(list_points).post(create_point).delete(clear_points),
        )
        .route("/points/import", post(import_points))
        .route("/points/colors", post(update_colors))
        .route(
            "/points/{id}",
            axum::routing::put(update_point).delete(delete_point),
        )
        .route("/files", post(upload_file))
        .route("/files/{name}", get(download_file))
        .route("/tiles", post(store_tile).delete(clear_tiles))
        .route("/tiles/cached", post(cached_tiles))
        .route("/tiles/stats", get(tile_stats))
        .route("/tiles/{id}", get(download_tile))
        .route("/tilesets", get(list_tilesets).post(store_tileset))
        .route("/tilesets/remove", post(remove_tileset))
        .layer(DefaultBodyLimit::max(64 * 1024 * 1024))
        .layer(middleware::from_fn_with_state(state.clone(), authorize))
        .with_state(state)
}
async fn authorize(State(state): State<AppState>, request: Request, next: Next) -> Response {
    if let Some(token) = &state.token {
        let expected = format!("Bearer {token}");
        if request
            .headers()
            .get(header::AUTHORIZATION)
            .and_then(|v| v.to_str().ok())
            != Some(expected.as_str())
        {
            return (
                StatusCode::UNAUTHORIZED,
                Json(json!({"error": "Unauthorized"})),
            )
                .into_response();
        }
    }
    next.run(request).await
}
async fn health(State(state): State<AppState>) -> Result<Json<Value>> {
    // ORM read also checks that the database and application schema are usable.
    point::Entity::find().limit(1).all(&state.db).await?;
    Ok(Json(json!({"status":"ok"})))
}
async fn list_points(State(state): State<AppState>) -> Result<Json<Vec<Point>>> {
    Ok(Json(
        point::Entity::find()
            .order_by_asc(point::Column::Id)
            .all(&state.db)
            .await?
            .into_iter()
            .map(Point::from)
            .collect(),
    ))
}
async fn create_point(
    State(state): State<AppState>,
    Json(mut input): Json<Point>,
) -> Result<Json<Point>> {
    input.normalize()?;
    input.active().insert(&state.db).await?;
    Ok(Json(input))
}
async fn update_point(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(mut input): Json<Point>,
) -> Result<Json<Point>> {
    input.id = id;
    input.normalize()?;
    if point::Entity::find_by_id(&input.id)
        .one(&state.db)
        .await?
        .is_none()
    {
        return Err(missing());
    }
    input.active().update(&state.db).await?;
    Ok(Json(input))
}
async fn import_points(
    State(state): State<AppState>,
    Json(mut points): Json<Vec<Point>>,
) -> Result<Json<Value>> {
    for point in &mut points {
        point.normalize()?;
    }
    let tx = state
        .db
        .begin_with_config(Some(IsolationLevel::Serializable), None)
        .await?;
    let existing = point::Entity::find().all(&tx).await?;
    let mut ids: HashSet<_> = existing.iter().map(|p| p.id.clone()).collect();
    let mut identities: HashSet<_> = existing.iter().map(|p| p.identity_key.clone()).collect();
    let mut imported = vec![];
    for point in points {
        if ids.contains(&point.id) || identities.contains(&point.identity()) {
            continue;
        }
        point.active().insert(&tx).await?;
        ids.insert(point.id.clone());
        identities.insert(point.identity());
        imported.push(point);
    }
    tx.commit().await?;
    Ok(Json(json!({"points": imported})))
}
async fn update_colors(
    State(state): State<AppState>,
    Json(colors): Json<HashMap<String, String>>,
) -> Result<Json<Value>> {
    let tx = state.db.begin().await?;
    let mut count = 0;
    for (id, color) in colors {
        if let Some(model) = point::Entity::find_by_id(&id).one(&tx).await? {
            let mut point = Point::from(model);
            point.color = color;
            point.normalize()?;
            point::ActiveModel {
                id: Set(id),
                color: Set(point.color),
                ..Default::default()
            }
            .update(&tx)
            .await?;
            count += 1;
        }
    }
    tx.commit().await?;
    Ok(Json(json!({"updated":count})))
}
async fn delete_point(State(state): State<AppState>, Path(id): Path<String>) -> Result<StatusCode> {
    let tx = state.db.begin().await?;
    let model = point::Entity::find_by_id(&id)
        .one(&tx)
        .await?
        .ok_or_else(missing)?;
    let deleted = Point::from(model);
    point::Entity::delete_by_id(id).exec(&tx).await?;
    let referenced: HashSet<String> = point::Entity::find()
        .all(&tx)
        .await?
        .into_iter()
        .flat_map(|p| Point::from(p).file_names)
        .collect();
    for name in deleted.file_names {
        if !referenced.contains(&name) {
            file::Entity::delete_by_id(name).exec(&tx).await?;
        }
    }
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
async fn clear_points(State(state): State<AppState>) -> Result<StatusCode> {
    let tx = state.db.begin().await?;
    point::Entity::delete_many().exec(&tx).await?;
    file::Entity::delete_many().exec(&tx).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

#[derive(Deserialize)]
struct FileUpload {
    name: String,
    data: String,
}
async fn upload_file(
    State(state): State<AppState>,
    Json(input): Json<FileUpload>,
) -> Result<Json<Value>> {
    validate_name(&input.name)?;
    let data = STANDARD
        .decode(&input.data)
        .map_err(|_| bad("Invalid base64 file"))?;
    let sha256 = digest(&data);
    let mut name = input.name;
    if let Some(existing) = file::Entity::find_by_id(&name).one(&state.db).await? {
        if existing.sha256 == sha256 {
            return Ok(Json(json!({"name":name})));
        }
        name = format!("{}_{}", uuid::Uuid::new_v4(), name);
        validate_name(&name)?;
    }
    file::ActiveModel {
        name: Set(name.clone()),
        data: Set(data),
        sha256: Set(sha256),
    }
    .insert(&state.db)
    .await?;
    Ok(Json(json!({"name":name})))
}
async fn download_file(
    State(state): State<AppState>,
    Path(name): Path<String>,
) -> Result<Response> {
    validate_name(&name)?;
    let file = file::Entity::find_by_id(name)
        .one(&state.db)
        .await?
        .ok_or_else(missing)?;
    Ok((
        [(header::CONTENT_TYPE, "application/octet-stream")],
        Body::from(file.data),
    )
        .into_response())
}
#[derive(Deserialize)]
struct TileUpload {
    url: String,
    data: String,
    #[serde(default)]
    added_date: String,
}
async fn store_tile(
    State(state): State<AppState>,
    Json(input): Json<TileUpload>,
) -> Result<StatusCode> {
    if input.url.len() > 2048
        || !(input.url.starts_with("https://") || input.url.starts_with("http://"))
    {
        return Err(bad("Invalid tile URL"));
    }
    let data = STANDARD
        .decode(&input.data)
        .map_err(|_| bad("Invalid base64 tile"))?;
    let id = digest(input.url.as_bytes());
    let tx = state.db.begin().await?;
    if tile::Entity::find_by_id(&id).one(&tx).await?.is_none() {
        tile::ActiveModel {
            id: Set(id),
            url: Set(input.url),
            byte_len: Set(data.len() as i64),
            data: Set(data),
            access_count: Set(0),
            added_date: Set(input.added_date),
            last_access: Set(None),
        }
        .insert(&tx)
        .await?;
    }
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
async fn download_tile(State(state): State<AppState>, Path(id): Path<String>) -> Result<Response> {
    let model = tile::Entity::find_by_id(id)
        .one(&state.db)
        .await?
        .ok_or_else(missing)?;
    let data = model.data.clone();
    let count = model.access_count + 1;
    let mut active = model.into_active_model();
    active.access_count = Set(count);
    active.update(&state.db).await?;
    Ok(([(header::CONTENT_TYPE, "image/png")], Body::from(data)).into_response())
}
async fn cached_tiles(
    State(state): State<AppState>,
    Json(urls): Json<Vec<String>>,
) -> Result<Json<Vec<String>>> {
    if urls.len() > 1000 {
        return Err(bad("At most 1000 tile URLs per batch"));
    }
    Ok(Json(
        tile::Entity::find()
            .filter(tile::Column::Url.is_in(urls))
            .select_only()
            .column(tile::Column::Url)
            .into_tuple::<String>()
            .all(&state.db)
            .await?,
    ))
}
async fn list_tilesets(State(state): State<AppState>) -> Result<Json<Value>> {
    let sets = tileset::Entity::find().all(&state.db).await?;
    let mut result = serde_json::Map::new();
    for set in sets {
        result.insert(
            set.name,
            json!({"bounds":set.bounds,"min_zoom":set.min_zoom,"max_zoom":set.max_zoom}),
        );
    }
    Ok(Json(Value::Object(result)))
}
#[derive(Deserialize)]
struct TilesetInput {
    name: String,
    bounds: [f64; 4],
    min_zoom: i32,
    max_zoom: i32,
    #[serde(default)]
    created_date: String,
}
async fn store_tileset(
    State(state): State<AppState>,
    Json(input): Json<TilesetInput>,
) -> Result<StatusCode> {
    if input.name.is_empty()
        || input.min_zoom < 0
        || input.max_zoom > 20
        || input.min_zoom > input.max_zoom
    {
        return Err(bad("Invalid tileset"));
    }
    let active = tileset::ActiveModel {
        name: Set(input.name.clone()),
        bounds: Set(json!(input.bounds)),
        min_zoom: Set(input.min_zoom),
        max_zoom: Set(input.max_zoom),
        created_date: Set(input.created_date),
    };
    if tileset::Entity::find_by_id(&input.name)
        .one(&state.db)
        .await?
        .is_some()
    {
        active.update(&state.db).await?;
    } else {
        active.insert(&state.db).await?;
    }
    Ok(StatusCode::NO_CONTENT)
}
async fn tile_stats(State(state): State<AppState>) -> Result<Json<Value>> {
    let rows = tile::Entity::find()
        .select_only()
        .column(tile::Column::Url)
        .column(tile::Column::ByteLen)
        .column(tile::Column::AccessCount)
        .order_by_desc(tile::Column::AccessCount)
        .into_tuple::<(String, i64, i64)>()
        .all(&state.db)
        .await?;
    let bytes: i64 = rows.iter().map(|r| r.1).sum();
    let popular: Vec<_> = rows
        .iter()
        .filter(|r| r.2 > 0)
        .take(10)
        .map(|r| (&r.0, r.2))
        .collect();
    let sets = list_tilesets(State(state)).await?.0;
    Ok(Json(
        json!({"total_tiles":rows.len(),"total_tilesets":sets.as_object().map_or(0, |s| s.len()),"total_size_mb":(bytes as f64 / 1048576.0 * 100.0).round()/100.0,"popular_tiles":popular,"tilesets":sets}),
    ))
}
async fn clear_tiles(State(state): State<AppState>) -> Result<StatusCode> {
    let tx = state.db.begin().await?;
    tile::Entity::delete_many().exec(&tx).await?;
    tileset::Entity::delete_many().exec(&tx).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
#[derive(Deserialize)]
struct RemoveTileset {
    name: String,
    urls: Vec<String>,
}
async fn remove_tileset(
    State(state): State<AppState>,
    Json(input): Json<RemoveTileset>,
) -> Result<Json<Value>> {
    let tx = state.db.begin().await?;
    if tileset::Entity::find_by_id(&input.name)
        .one(&tx)
        .await?
        .is_none()
    {
        return Err(missing());
    }
    let mut removed = 0;
    for urls in input.urls.chunks(500) {
        removed += tile::Entity::delete_many()
            .filter(tile::Column::Url.is_in(urls.iter().cloned()))
            .exec(&tx)
            .await?
            .rows_affected;
    }
    tileset::Entity::delete_by_id(input.name).exec(&tx).await?;
    tx.commit().await?;
    Ok(Json(json!({"removed_tiles":removed})))
}
