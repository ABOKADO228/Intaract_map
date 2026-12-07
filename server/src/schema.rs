use crate::entities::{file, point, tile, tileset};
use sea_orm::{DatabaseConnection, DbErr};

pub async fn migrate(db: &DatabaseConnection) -> std::result::Result<(), DbErr> {
    db.get_schema_builder()
        .register(point::Entity)
        .register(file::Entity)
        .register(tile::Entity)
        .register(tileset::Entity)
        .sync(db)
        .await
}
