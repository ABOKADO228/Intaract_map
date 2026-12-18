//! Read-only legacy SQLite access is also SeaORM. Destination writes are transactional.
use crate::{Point, digest, entities as target};
use sea_orm::{
    ActiveModelTrait, ColumnTrait, Database, DatabaseConnection, EntityTrait, QueryFilter,
    QueryOrder, Set, TransactionTrait,
};
use serde_json::json;
use std::{collections::HashMap, path::Path};

pub mod archives;
mod entities;
use self::entities::{attachment, point, tile, tileset};

type Error = Box<dyn std::error::Error + Send + Sync>;
pub(crate) async fn legacy_db(path: &Path) -> Result<DatabaseConnection, Error> {
    if !path.is_file() {
        return Err(format!("Missing legacy database: {}", path.display()).into());
    }
    let path = path
        .canonicalize()?
        .to_string_lossy()
        .trim_start_matches(r"\\?\")
        .replace('\\', "/");
    Ok(Database::connect(format!("sqlite://{path}?mode=ro")).await?)
}
fn read_file(directory: &Path, name: &str) -> Result<Vec<u8>, Error> {
    crate::validate_name(name)?;
    Ok(std::fs::read(directory.join(name))?)
}

/// Shared legacy reader. Opening the source is always read-only; no schema sync is run.
pub(crate) async fn read_points(db: &DatabaseConnection) -> Result<Vec<Point>, Error> {
    let rows = point::Entity::find()
        .order_by_asc(point::Column::Id)
        .all(db)
        .await?;
    let attachments = attachment::Entity::find()
        .order_by_asc(attachment::Column::Id)
        .all(db)
        .await?;
    let mut files_by_point: HashMap<String, Vec<String>> = HashMap::new();
    for file in attachments {
        files_by_point
            .entry(file.point_id)
            .or_default()
            .push(file.file_name);
    }
    rows.into_iter()
        .map(|old| {
            let primary = old.file_name.unwrap_or_default();
            let mut names = vec![];
            if !primary.is_empty() {
                names.push(primary.clone());
            }
            names.extend(files_by_point.remove(&old.id).unwrap_or_default());
            let mut point = Point {
                id: old.id,
                lat: old.lat.ok_or("Legacy point has no latitude")?,
                lng: old.lng.ok_or("Legacy point has no longitude")?,
                name: old.name,
                deep: old.deep,
                filters: old.filters,
                debit: old.debit,
                comments: old.comments,
                color: old.color.unwrap_or_default(),
                file_name: primary,
                file_names: names,
            };
            point.normalize()?;
            Ok(point)
        })
        .collect()
}

pub async fn import_legacy(
    db: &DatabaseConnection,
    directory: &Path,
) -> Result<serde_json::Value, Error> {
    let points_db = legacy_db(&directory.join("data.db")).await?;
    let tiles_db = legacy_db(&directory.join("tiles.db")).await?;
    let points = read_points(&points_db).await?;
    points_db.close().await?;
    let tiles = tile::Entity::find().all(&tiles_db).await?;
    let tilesets = tileset::Entity::find().all(&tiles_db).await?;
    let tx = db.begin().await?;
    let mut added_points = 0;
    let mut added_files = 0;
    let mut added_tiles = 0;
    let mut added_sets = 0;
    for point in points {
        if target::point::Entity::find_by_id(&point.id)
            .one(&tx)
            .await?
            .is_some()
        {
            continue;
        }
        for name in &point.file_names {
            let data = read_file(&directory.join("files"), name)?;
            let checksum = digest(&data);
            if let Some(existing) = target::file::Entity::find_by_id(name).one(&tx).await? {
                if existing.sha256 != checksum {
                    return Err(format!("Conflicting attachment: {name}").into());
                }
            } else {
                target::file::ActiveModel {
                    name: Set(name.clone()),
                    data: Set(data),
                    sha256: Set(checksum),
                }
                .insert(&tx)
                .await?;
                added_files += 1;
            }
        }
        point.active().insert(&tx).await?;
        added_points += 1;
    }
    for chunk in tiles.chunks(100) {
        let mut batch = vec![];
        let mut checksums = HashMap::new();
        for old in chunk {
            let data = read_file(
                &directory.join("tiles"),
                old.filename
                    .as_deref()
                    .ok_or("Legacy tile has no filename")?,
            )?;
            checksums.insert(digest(old.url.as_bytes()), digest(&data));
            batch.push(target::tile::ActiveModel {
                id: Set(digest(old.url.as_bytes())),
                url: Set(old.url.clone()),
                byte_len: Set(data.len() as i64),
                data: Set(data),
                access_count: Set(old.access_count.unwrap_or(0)),
                added_date: Set(old.added_date.clone().unwrap_or_default()),
                last_access: Set(old.last_access.clone()),
            });
        }
        added_tiles += target::tile::Entity::insert_many(batch)
            .on_conflict(
                sea_orm::sea_query::OnConflict::column(target::tile::Column::Id)
                    .do_nothing()
                    .to_owned(),
            )
            .exec_without_returning(&tx)
            .await?;
        let stored = target::tile::Entity::find()
            .filter(target::tile::Column::Id.is_in(checksums.keys().cloned()))
            .all(&tx)
            .await?;
        if stored.len() != checksums.len()
            || stored
                .iter()
                .any(|tile| checksums[&tile.id] != digest(&tile.data))
        {
            return Err("Migrated tile checksum mismatch; transaction rolled back".into());
        }
    }
    for old in tilesets {
        if target::tileset::Entity::find_by_id(&old.name)
            .one(&tx)
            .await?
            .is_some()
        {
            continue;
        }
        target::tileset::ActiveModel {
            name: Set(old.name),
            bounds: Set(serde_json::from_str(
                old.bounds.as_deref().ok_or("Missing tileset bounds")?,
            )?),
            min_zoom: Set(old.min_zoom.ok_or("Missing minimum zoom")?),
            max_zoom: Set(old.max_zoom.ok_or("Missing maximum zoom")?),
            created_date: Set(old.created_date.unwrap_or_default()),
        }
        .insert(&tx)
        .await?;
        added_sets += 1;
    }
    tx.commit().await?;
    Ok(
        json!({"points_added":added_points,"files_added":added_files,"tiles_added":added_tiles,"tilesets_added":added_sets}),
    )
}
