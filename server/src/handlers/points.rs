use crate::{
    AppState, Point,
    entities::{file, point},
    error::{Result, missing},
};
use axum::{
    Json,
    extract::{Path, State},
    http::StatusCode,
};
use sea_orm::{ActiveModelTrait, EntityTrait, IsolationLevel, QueryOrder, Set, TransactionTrait};
use serde_json::{Value, json};
use std::collections::{HashMap, HashSet};

pub(crate) async fn list_points(State(state): State<AppState>) -> Result<Json<Vec<Point>>> {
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
pub(crate) async fn create_point(
    State(state): State<AppState>,
    Json(mut input): Json<Point>,
) -> Result<Json<Point>> {
    input.normalize()?;
    input.active().insert(&state.db).await?;
    Ok(Json(input))
}
pub(crate) async fn update_point(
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
pub(crate) async fn import_points(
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
pub(crate) async fn update_colors(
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
pub(crate) async fn delete_point(
    State(state): State<AppState>,
    Path(id): Path<String>,
) -> Result<StatusCode> {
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
pub(crate) async fn clear_points(State(state): State<AppState>) -> Result<StatusCode> {
    let tx = state.db.begin().await?;
    point::Entity::delete_many().exec(&tx).await?;
    file::Entity::delete_many().exec(&tx).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
