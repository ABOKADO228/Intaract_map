use crate::{
    AppState, digest,
    entities::file,
    error::{Result, bad, missing},
    models::validate_name,
};
use axum::{
    Json,
    body::Body,
    extract::{Path, State},
    http::header,
    response::{IntoResponse, Response},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use sea_orm::{ActiveModelTrait, EntityTrait, Set};
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Deserialize)]
pub(crate) struct FileUpload {
    name: String,
    data: String,
}
pub(crate) async fn upload_file(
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
pub(crate) async fn download_file(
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
