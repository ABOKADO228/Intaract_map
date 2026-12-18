//! Compare-and-swap changes and durable receipts make disconnected retries safe.
use crate::{
    AppState, Point,
    entities::{point, sync_receipt},
    error::{Result, bad},
};
use axum::{Json, extract::State};
use sea_orm::{ActiveModelTrait, EntityTrait, IsolationLevel, Set, TransactionTrait};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

#[derive(Deserialize, Serialize)]
pub(crate) struct Change {
    id: String,
    point_id: String,
    base: Option<Point>,
    point: Option<Point>,
}

pub(crate) async fn apply(
    State(state): State<AppState>,
    Json(mut input): Json<Change>,
) -> Result<Json<Value>> {
    if input.id.is_empty()
        || input.id.len() > 255
        || input.point_id.is_empty()
        || input.point_id.len() > 255
    {
        return Err(bad("Invalid change id"));
    }
    for p in [&mut input.base, &mut input.point].into_iter().flatten() {
        if p.id != input.point_id {
            return Err(bad("Point id mismatch"));
        }
        p.normalize()?;
    }
    let payload = json!(input);
    let tx = state
        .db
        .begin_with_config(Some(IsolationLevel::Serializable), None)
        .await?;
    if let Some(receipt) = sync_receipt::Entity::find_by_id(&input.id).one(&tx).await? {
        if receipt.payload != payload {
            return Err(bad("Change id already used"));
        }
        return Ok(Json(receipt.result));
    }
    let current = point::Entity::find_by_id(&input.point_id)
        .one(&tx)
        .await?
        .map(Point::from);
    let result = if json!(current) != json!(input.base) {
        json!({"status":"conflict", "current":current})
    } else {
        match input.point.as_ref() {
            Some(p) if current.is_some() => {
                p.active().update(&tx).await?;
            }
            Some(p) => {
                p.active().insert(&tx).await?;
            }
            None => {
                point::Entity::delete_by_id(&input.point_id)
                    .exec(&tx)
                    .await?;
            }
        }
        // Files are retained: another offline device may still reference them.
        json!({"status":"applied", "current":input.point})
    };
    sync_receipt::ActiveModel {
        id: Set(input.id),
        payload: Set(payload),
        result: Set(result.clone()),
    }
    .insert(&tx)
    .await?;
    tx.commit().await?;
    Ok(Json(result))
}
