use crate::{
    entities::point,
    error::Result,
    handlers::{files, points, tiles, tilesets},
};
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, Request, State},
    http::{StatusCode, header},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use sea_orm::{DatabaseConnection, EntityTrait, QuerySelect};
use serde_json::{Value, json};

#[derive(Clone)]
pub struct AppState {
    pub db: DatabaseConnection,
    pub token: Option<String>,
}

pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/health", get(health))
        .route(
            "/points",
            get(points::list_points)
                .post(points::create_point)
                .delete(points::clear_points),
        )
        .route("/points/import", post(points::import_points))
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
