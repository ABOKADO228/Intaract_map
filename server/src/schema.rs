use crate::entities::{file, point, tile, tileset};
use sea_orm::{DatabaseConnection, DbErr, RuntimeErr, TransactionTrait};
use std::time::Duration;

pub async fn migrate(db: &DatabaseConnection) -> std::result::Result<(), DbErr> {
    // Schema discovery and creation must commit together. Another process can create
    // the same objects after discovery; roll back that attempt and discover again.
    for attempt in 0..10 {
        let tx = db.begin().await?;
        let result = db
            .get_schema_builder()
            .register(point::Entity)
            .register(file::Entity)
            .register(tile::Entity)
            .register(tileset::Entity)
            .register(crate::entities::sync_receipt::Entity)
            .register(crate::entities::account::Entity)
            .register(crate::entities::session::Entity)
            .register(crate::entities::server_auth::Entity)
            .sync(&tx)
            .await;
        match result {
            Ok(()) => return tx.commit().await,
            Err(error) => {
                tx.rollback().await?;
                if attempt == 9 || !is_concurrent_creation(&error) {
                    return Err(error);
                }
                tokio::time::sleep(Duration::from_millis(50 * (attempt + 1))).await;
            }
        }
    }
    unreachable!()
}

fn is_concurrent_creation(error: &DbErr) -> bool {
    if let DbErr::Exec(RuntimeErr::SqlxError(driver))
    | DbErr::Query(RuntimeErr::SqlxError(driver)) = error
    {
        return driver
            .as_database_error()
            .and_then(|e| e.code())
            .is_some_and(|code|
            // duplicate_table, duplicate_object, or a concurrent catalog insertion.
            matches!(code.as_ref(), "42P07" | "42710" | "23505"));
    }
    false
}
