use crate::{
    AppState,
    entities::{tile, tileset},
    error::{Result, bad, missing},
};
use axum::{Json, extract::State, http::StatusCode};
use sea_orm::{ActiveModelTrait, ColumnTrait, EntityTrait, QueryFilter, Set, TransactionTrait};
use serde::Deserialize;
use serde_json::{Value, json};

pub(crate) async fn list_tilesets(State(state): State<AppState>) -> Result<Json<Value>> {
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
pub(crate) struct TilesetInput {
    name: String,
    bounds: [f64; 4],
    min_zoom: i32,
    max_zoom: i32,
    #[serde(default)]
    created_date: String,
}
pub(crate) async fn store_tileset(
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

#[derive(Deserialize)]
pub(crate) struct RemoveTileset {
    name: String,
    urls: Vec<String>,
}
pub(crate) async fn remove_tileset(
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
