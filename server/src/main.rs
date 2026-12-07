use intaract_map_server::{AppState, migrate, router};
use sea_orm::{ConnectOptions, Database};
use std::{env, net::SocketAddr, time::Duration};

#[tokio::main(worker_threads = 2)]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let url = env::var("DATABASE_URL")?;
    if !url.starts_with("postgres://") && !url.starts_with("postgresql://") {
        return Err(
            "The server requires PostgreSQL; SQLite is only used by the legacy importer".into(),
        );
    }
    let address: SocketAddr = env::var("MAP_SERVER_BIND")
        .unwrap_or_else(|_| "127.0.0.1:8080".into())
        .parse()?;
    let token = env::var("MAP_API_TOKEN").ok().filter(|s| !s.is_empty());
    if !address.ip().is_loopback() && token.is_none() {
        return Err("MAP_API_TOKEN is required when listening outside loopback".into());
    }
    let mut options = ConnectOptions::new(url);
    options
        .max_connections(10)
        .connect_timeout(Duration::from_secs(10))
        .sqlx_logging(false);
    let db = Database::connect(options).await?;
    migrate(&db).await?;
    let listener = tokio::net::TcpListener::bind(address).await?;
    println!(
        "Intaract Map server listening on {}",
        listener.local_addr()?
    );
    axum::serve(listener, router(AppState { db, token }))
        .with_graceful_shutdown(async {
            let _ = tokio::signal::ctrl_c().await;
        })
        .await?;
    Ok(())
}
