use crate::{
    entities::point,
    error::Result,
    handlers::{archives, files, points, tiles, tilesets},
};
use axum::{
    Extension, Json, Router,
    extract::{DefaultBodyLimit, Request, State},
    http::{StatusCode, header},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use sea_orm::{DatabaseConnection, EntityTrait, QuerySelect};
use serde_json::{Value, json};
use std::sync::Arc;
use tower_http::cors::CorsLayer;

#[derive(Clone)]
pub struct AppState {
    pub db: DatabaseConnection,
    pub token: Option<String>,
}

pub fn router(state: AppState) -> Router {
    let origins: Vec<axum::http::HeaderValue> = std::env::var("MAP_WEB_ORIGINS")
        .unwrap_or_else(|_| "http://localhost:5173".into())
        .split(',')
        .filter_map(|origin| origin.trim().parse().ok())
        .collect();
    Router::new()
        .route("/ai/status", get(crate::assistant::status))
        .route("/ai/chat", post(crate::assistant::chat))
        .route("/ai/import/preview", post(crate::assistant_import::preview))
        .route("/ai/import/apply", post(crate::assistant_import::apply))
        .route("/ai/import/review", post(crate::assistant_import::review))
        .route("/health", get(health))
        .route("/sync", post(crate::handlers::sync::apply))
        .route("/offline/package", post(crate::handlers::offline::download))
        .route(
            "/points",
            get(points::list_points)
                .post(points::create_point)
                .delete(points::clear_points),
        )
        .route("/points/import", post(points::import_points))
        .route("/archives/legacy/import", post(archives::import_legacy))
        .route("/archives/legacy/export", get(archives::export_legacy))
        .route("/points/colors", post(points::update_colors))
        .route(
            "/points/{id}",
            axum::routing::put(points::update_point).delete(points::delete_point),
        )
        .route("/files", post(files::upload_file))
        .route("/files/{name}", get(files::download_file))
        .route("/tiles", post(tiles::store_tile).delete(tiles::clear_tiles))
        .route("/tiles/cached", post(tiles::cached_tiles))
        .route("/tiles/stats", get(tiles::tile_stats))
        .route("/tiles/{id}", get(tiles::download_tile))
        .route(
            "/tilesets",
            get(tilesets::list_tilesets).post(tilesets::store_tileset),
        )
        .route("/tilesets/remove", post(tilesets::remove_tileset))
        .layer(DefaultBodyLimit::max(64 * 1024 * 1024))
        .layer(middleware::from_fn_with_state(state.clone(), authorize))
        .layer(Extension(Arc::new(crate::assistant::Assistant::from_env())))
        .layer(
            CorsLayer::new()
                .allow_origin(origins)
                .allow_methods([
                    axum::http::Method::GET,
                    axum::http::Method::POST,
                    axum::http::Method::PUT,
                    axum::http::Method::DELETE,
                    axum::http::Method::OPTIONS,
                ])
                .allow_headers([header::AUTHORIZATION, header::CONTENT_TYPE]),
        )
        .with_state(state)
}
async fn authorize(State(state): State<AppState>, request: Request, next: Next) -> Response {
    let authorized = state.token.as_deref().is_some_and(|password| {
        crate::auth::matches_password(
            password,
            request
                .headers()
                .get(header::AUTHORIZATION)
                .and_then(|v| v.to_str().ok()),
        )
    });
    if !authorized {
        return (
            StatusCode::UNAUTHORIZED,
            Json(json!({"error": "Неверный или отсутствующий пароль сервера."})),
        )
            .into_response();
    }
    next.run(request).await
}
async fn health(State(state): State<AppState>) -> Result<Json<Value>> {
    // ORM read also checks that the database and application schema are usable.
    point::Entity::find().limit(1).all(&state.db).await?;
    Ok(Json(json!({"status":"ok"})))
}
