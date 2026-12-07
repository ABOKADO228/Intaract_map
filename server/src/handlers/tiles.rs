use super::tilesets::list_tilesets;
use crate::{
    AppState, digest,
    entities::{tile, tileset},
    error::{Result, bad, missing},
};
use axum::{
    Json,
    body::Body,
    extract::{Path, State},
    http::{StatusCode, header},
    response::{IntoResponse, Response},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use sea_orm::{
    ActiveModelTrait, ColumnTrait, EntityTrait, IntoActiveModel, QueryFilter, QueryOrder,
    QuerySelect, Set, TransactionTrait,
};
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Deserialize)]
pub(crate) struct TileUpload {
    url: String,
    data: String,
    #[serde(default)]
    added_date: String,
}
pub(crate) async fn store_tile(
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
pub(crate) async fn download_tile(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> Result<Response> {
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
pub(crate) async fn cached_tiles(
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

pub(crate) async fn tile_stats(State(state): State<AppState>) -> Result<Json<Value>> {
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
pub(crate) async fn clear_tiles(State(state): State<AppState>) -> Result<StatusCode> {
    let tx = state.db.begin().await?;
    tile::Entity::delete_many().exec(&tx).await?;
    tileset::Entity::delete_many().exec(&tx).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
