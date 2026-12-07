use intaract_map_server::{legacy::import_legacy, migrate};
use sea_orm::Database;

#[tokio::main(worker_threads = 2)]
async fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let directory = std::env::args_os()
        .nth(1)
        .ok_or("Usage: import-legacy <old desktop data directory>")?;
    let url = std::env::var("DATABASE_URL")?;
    if !url.starts_with("postgres://") && !url.starts_with("postgresql://") {
        return Err("Destination must be PostgreSQL".into());
    }
    let db = Database::connect(url).await?;
    migrate(&db).await?;
    let result = import_legacy(&db, std::path::Path::new(&directory)).await?;
    println!("{result}");
    Ok(())
}
