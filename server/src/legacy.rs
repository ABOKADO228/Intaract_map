//! Read-only legacy SQLite access is also SeaORM. Destination writes are transactional.
use crate::{Point, digest, entities};
use sea_orm::{
    ActiveModelTrait, ColumnTrait, Database, DatabaseConnection, EntityTrait, QueryFilter, Set,
    TransactionTrait,
};
use serde_json::json;
use std::{collections::HashMap, path::Path};

mod point {
    use sea_orm::entity::prelude::*;
    #[derive(Clone, Debug, PartialEq, DeriveEntityModel)]
    #[sea_orm(table_name = "points")]
    pub struct Model {
        #[sea_orm(primary_key, auto_increment = false)]
        pub id: String,
        pub lat: Option<f64>,
        pub lng: Option<f64>,
        pub name: Option<String>,
        pub deep: Option<String>,
        pub filters: Option<String>,
        pub debit: Option<String>,
        pub comments: Option<String>,
        pub color: Option<String>,
        #[sea_orm(column_name = "fileName")]
        pub file_name: Option<String>,
    }
    #[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
    pub enum Relation {}
    impl ActiveModelBehavior for ActiveModel {}
}
mod attachment {
    use sea_orm::entity::prelude::*;
    #[derive(Clone, Debug, PartialEq, DeriveEntityModel)]
    #[sea_orm(table_name = "attachments")]
    pub struct Model {
        #[sea_orm(primary_key)]
        pub id: i32,
        pub point_id: String,
        pub file_name: String,
    }
    #[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
    pub enum Relation {}
    impl ActiveModelBehavior for ActiveModel {}
}
mod tile {
    use sea_orm::entity::prelude::*;
    #[derive(Clone, Debug, PartialEq, DeriveEntityModel)]
    #[sea_orm(table_name = "tiles")]
    pub struct Model {
        #[sea_orm(primary_key, auto_increment = false)]
        pub url: String,
        pub filename: Option<String>,
        pub added_date: Option<String>,
        pub access_count: Option<i64>,
        pub last_access: Option<String>,
    }
    #[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
    pub enum Relation {}
    impl ActiveModelBehavior for ActiveModel {}
}
mod tileset {
    use sea_orm::entity::prelude::*;
    #[derive(Clone, Debug, PartialEq, DeriveEntityModel)]
    #[sea_orm(table_name = "tilesets")]
    pub struct Model {
        #[sea_orm(primary_key, auto_increment = false)]
        pub name: String,
        pub bounds: Option<String>,
        pub min_zoom: Option<i32>,
        pub max_zoom: Option<i32>,
        pub created_date: Option<String>,
    }
    #[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
    pub enum Relation {}
    impl ActiveModelBehavior for ActiveModel {}
}

type Error = Box<dyn std::error::Error + Send + Sync>;
async fn legacy_db(path: &Path) -> Result<DatabaseConnection, Error> {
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

pub async fn import_legacy(
    db: &DatabaseConnection,
    directory: &Path,
) -> Result<serde_json::Value, Error> {
    let points_db = legacy_db(&directory.join("data.db")).await?;
    let tiles_db = legacy_db(&directory.join("tiles.db")).await?;
    let points = point::Entity::find().all(&points_db).await?;
    let attachments = attachment::Entity::find().all(&points_db).await?;
    let tiles = tile::Entity::find().all(&tiles_db).await?;
    let tilesets = tileset::Entity::find().all(&tiles_db).await?;
    let mut files_by_point: HashMap<String, Vec<String>> = HashMap::new();
    for file in attachments {
        files_by_point
            .entry(file.point_id)
            .or_default()
            .push(file.file_name);
    }
    let tx = db.begin().await?;
    let mut added_points = 0;
    let mut added_files = 0;
    let mut added_tiles = 0;
    let mut added_sets = 0;
    for old in points {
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
            file_name: old.file_name.unwrap_or_default(),
            file_names: vec![],
        };
        point.file_names = files_by_point.remove(&point.id).unwrap_or_default();
        point.normalize()?;
        if entities::point::Entity::find_by_id(&point.id)
            .one(&tx)
            .await?
            .is_some()
        {
            continue;
        }
        for name in &point.file_names {
            let data = read_file(&directory.join("files"), name)?;
            let checksum = digest(&data);
            if let Some(existing) = entities::file::Entity::find_by_id(name).one(&tx).await? {
                if existing.sha256 != checksum {
                    return Err(format!("Conflicting attachment: {name}").into());
                }
            } else {
                entities::file::ActiveModel {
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
            batch.push(entities::tile::ActiveModel {
                id: Set(digest(old.url.as_bytes())),
                url: Set(old.url.clone()),
                byte_len: Set(data.len() as i64),
                data: Set(data),
                access_count: Set(old.access_count.unwrap_or(0)),
                added_date: Set(old.added_date.clone().unwrap_or_default()),
                last_access: Set(old.last_access.clone()),
            });
        }
        added_tiles += entities::tile::Entity::insert_many(batch)
            .on_conflict(
                sea_orm::sea_query::OnConflict::column(entities::tile::Column::Id)
                    .do_nothing()
                    .to_owned(),
            )
            .exec_without_returning(&tx)
            .await?;
        let stored = entities::tile::Entity::find()
            .filter(entities::tile::Column::Id.is_in(checksums.keys().cloned()))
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
        if entities::tileset::Entity::find_by_id(&old.name)
            .one(&tx)
            .await?
            .is_some()
        {
            continue;
        }
        entities::tileset::ActiveModel {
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
