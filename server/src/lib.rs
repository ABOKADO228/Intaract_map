mod accounts;
mod app;
mod assistant;
mod assistant_import;
mod auth;
mod checksum;
pub mod entities;
mod error;
mod geocoder;
mod handlers;
pub mod legacy;
mod mcp;
mod models;
mod schema;

pub use app::{AppState, router};
pub use auth::server_password;
pub use checksum::digest;
pub use error::{ApiError, Result};
pub use models::Point;
pub use schema::migrate;

pub(crate) use models::validate_name;
