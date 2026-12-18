//! SQLite is only a temporary interchange file. PostgreSQL remains the source of truth.
use super::{
    entities::{attachment, point as old_point},
    legacy_db, read_points,
};
use crate::{
    Point, digest,
    entities::{file, point},
    error::{Result, bad},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use sea_orm::{
    ActiveModelTrait, ConnectOptions, Database, DatabaseConnection, EntityTrait, IsolationLevel,
    QueryOrder, Set, TransactionTrait,
};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap, HashSet};

#[cfg(test)]
mod tests;

#[derive(Deserialize, Serialize)]
pub struct LegacyBundle {
    pub database: String,
    pub files: BTreeMap<String, String>,
    #[serde(default)]
    pub points_count: usize,
}

#[derive(Serialize)]
pub struct ImportReport {
    pub total: usize,
    pub imported: usize,
    pub skipped: usize,
    pub invalid: usize,
    pub files_imported: usize,
    pub missing_files: usize,
    pub points: Vec<Point>,
}

fn io_error(error: std::io::Error) -> crate::ApiError {
    eprintln!("Legacy archive staging failed: {error}");
    crate::ApiError(
        axum::http::StatusCode::INTERNAL_SERVER_ERROR,
        "Cannot stage legacy database".into(),
    )
}

pub async fn import_bundle(db: &DatabaseConnection, bundle: LegacyBundle) -> Result<ImportReport> {
    let data = STANDARD
        .decode(&bundle.database)
        .map_err(|_| bad("Invalid database base64"))?;
    if !data.starts_with(b"SQLite format 3\0") {
        return Err(bad("Expected a SQLite data.db"));
    }
    let temp = tempfile::tempdir().map_err(io_error)?;
    let path = temp.path().join("data.db");
    std::fs::write(&path, data).map_err(io_error)?;
    let source = legacy_db(&path)
        .await
        .map_err(|e| bad(&format!("Cannot open data.db: {e}")))?;
    let result = read_points(&source).await;
    source.close().await?;
    let points = result.map_err(|e| bad(&format!("Invalid legacy data.db: {e}")))?;
    let mut files = HashMap::new();
    for (name, data) in bundle.files {
        crate::validate_name(&name)?;
        files.insert(
            name,
            STANDARD
                .decode(data)
                .map_err(|_| bad("Invalid attachment base64"))?,
        );
    }
    let tx = db
        .begin_with_config(Some(IsolationLevel::Serializable), None)
        .await?;
    let existing = point::Entity::find().all(&tx).await?;
    let mut ids: HashSet<_> = existing.iter().map(|p| p.id.clone()).collect();
    let mut identities: HashSet<_> = existing.iter().map(|p| p.identity_key.clone()).collect();
    let mut report = ImportReport {
        total: points.len(),
        imported: 0,
        skipped: 0,
        invalid: 0,
        files_imported: 0,
        missing_files: 0,
        points: vec![],
    };
    // Reuse a renamed shared attachment across all imported points.
    let mut names: HashMap<String, String> = HashMap::new();
    for mut point in points {
        if ids.contains(&point.id) || identities.contains(&point.identity()) {
            report.skipped += 1;
            continue;
        }
        let mut imported_names = vec![];
        for name in &point.file_names {
            if let Some(mapped) = names.get(name) {
                imported_names.push(mapped.clone());
                continue;
            }
            let data = files
                .get(name)
                .ok_or_else(|| bad(&format!("Missing attachment: {name}")))?;
            let checksum = digest(data);
            let existing = file::Entity::find_by_id(name).one(&tx).await?;
            let mut mapped = name.clone();
            let reuse = existing.as_ref().is_some_and(|f| f.sha256 == checksum);
            if existing.is_some() && !reuse {
                // Keep UTF-8 filenames within the same length limit as ordinary uploads.
                let path = std::path::Path::new(name);
                let stem = path.file_stem().and_then(|s| s.to_str()).unwrap_or("file");
                let extension = path.extension().and_then(|s| s.to_str()).unwrap_or("");
                let stem: String = stem.chars().take(32).collect();
                let extension: String = extension.chars().take(12).collect();
                loop {
                    mapped = format!("{stem}_import_{}", uuid::Uuid::new_v4());
                    if !extension.is_empty() {
                        mapped.push('.');
                        mapped.push_str(&extension);
                    }
                    if file::Entity::find_by_id(&mapped).one(&tx).await?.is_none() {
                        break;
                    }
                }
            }
            if !reuse {
                file::ActiveModel {
                    name: Set(mapped.clone()),
                    data: Set(data.clone()),
                    sha256: Set(checksum),
                }
                .insert(&tx)
                .await?;
                report.files_imported += 1;
            }
            names.insert(name.clone(), mapped.clone());
            imported_names.push(mapped);
        }
        point.file_names = imported_names;
        point.file_name = point.file_names.first().cloned().unwrap_or_default();
        point.active().insert(&tx).await?;
        ids.insert(point.id.clone());
        identities.insert(point.identity());
        report.points.push(point);
    }
    tx.commit().await?;
    report.imported = report.points.len();
    Ok(report)
}

pub async fn export_bundle(db: &DatabaseConnection) -> Result<LegacyBundle> {
    // A consistent snapshot of both points and files, including concurrent edits.
    let tx = db
        .begin_with_config(Some(IsolationLevel::RepeatableRead), None)
        .await?;
    let points: Vec<Point> = point::Entity::find()
        .order_by_asc(point::Column::Id)
        .all(&tx)
        .await?
        .into_iter()
        .map(Point::from)
        .collect();
    let mut files = BTreeMap::new();
    for point in &points {
        for name in &point.file_names {
            if files.contains_key(name) {
                continue;
            }
            let stored = file::Entity::find_by_id(name)
                .one(&tx)
                .await?
                .ok_or_else(|| bad(&format!("Missing server attachment: {name}")))?;
            files.insert(name.clone(), STANDARD.encode(stored.data));
        }
    }
    tx.commit().await?;
    let temp = tempfile::tempdir().map_err(io_error)?;
    let path = temp.path().join("data.db");
    let sqlite_path = path.to_string_lossy().replace('\\', "/");
    let mut options = ConnectOptions::new(format!("sqlite://{sqlite_path}?mode=rwc"));
    options.max_connections(1).sqlx_logging(false);
    let output = Database::connect(options).await?;
    // Close even after failure, so Windows can clean up the temporary SQLite file.
    let result = write_database(&output, &points).await;
    output.close().await?;
    result?;
    Ok(LegacyBundle {
        database: STANDARD.encode(std::fs::read(path).map_err(io_error)?),
        files,
        points_count: points.len(),
    })
}

async fn write_database(db: &DatabaseConnection, points: &[Point]) -> Result<()> {
    db.get_schema_builder()
        .register(old_point::Entity)
        .register(attachment::Entity)
        .sync(db)
        .await?;
    let tx = db.begin().await?;
    for point in points {
        old_point::ActiveModel {
            id: Set(point.id.clone()),
            lat: Set(Some(point.lat)),
            lng: Set(Some(point.lng)),
            name: Set(point.name.clone()),
            deep: Set(point.deep.clone()),
            filters: Set(point.filters.clone()),
            debit: Set(point.debit.clone()),
            comments: Set(point.comments.clone()),
            color: Set(Some(point.color.clone())),
            file_name: Set(Some(point.file_name.clone())),
        }
        .insert(&tx)
        .await?;
        for name in &point.file_names {
            attachment::ActiveModel {
                point_id: Set(point.id.clone()),
                file_name: Set(name.clone()),
                ..Default::default()
            }
            .insert(&tx)
            .await?;
        }
    }
    tx.commit().await?;
    Ok(())
}
