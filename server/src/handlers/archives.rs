use crate::{
    AppState, Result,
    legacy::archives::{self, ImportReport, LegacyBundle},
};
use axum::{Json, extract::State};

pub(crate) async fn import_legacy(
    State(state): State<AppState>,
    Json(bundle): Json<LegacyBundle>,
) -> Result<Json<ImportReport>> {
    Ok(Json(archives::import_bundle(&state.db, bundle).await?))
}

pub(crate) async fn export_legacy(State(state): State<AppState>) -> Result<Json<LegacyBundle>> {
    Ok(Json(archives::export_bundle(&state.db).await?))
}
