//! User-initiated OpenFreeMap downloads; no OSM raster prefetch, no API key.
use crate::error::{ApiError, Result, bad};
use axum::{Json, http::StatusCode};
use base64::{Engine, engine::general_purpose::STANDARD};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{sync::LazyLock, time::Duration};
use tokio::sync::Semaphore;

const MAX_TILES: usize = 128;
const MAX_BYTES: usize = 15 * 1024 * 1024;
static DOWNLOADS: LazyLock<Semaphore> = LazyLock::new(|| Semaphore::new(2));

#[derive(Deserialize)]
pub(crate) struct Area {
    bounds: [f64; 4],
    max_zoom: u32,
}

fn coordinates(area: &Area) -> Result<Vec<(u32, u32, u32)>> {
    let [south, west, north, east] = area.bounds;
    if area.max_zoom > 14
        || !area.bounds.iter().all(|v| v.is_finite())
        || south < -85.05
        || north > 85.05
        || south >= north
        || west < -180.0
        || east > 180.0
        || west >= east
    {
        return Err(bad(
            "Выберите область в пределах карты, без пересечения линии перемены дат.",
        ));
    }
    let mut result = vec![];
    for z in 0..=area.max_zoom {
        let n = 2f64.powi(z as i32);
        let x = |v: f64| (((v + 180.0) / 360.0 * n).floor() as u32).min(n as u32 - 1);
        let y = |v: f64| {
            (((1.0 - v.to_radians().tan().asinh() / std::f64::consts::PI) / 2.0 * n).floor() as u32)
                .min(n as u32 - 1)
        };
        for tx in x(west)..=x(east) {
            for ty in y(north)..=y(south) {
                result.push((z, tx, ty));
                if result.len() > MAX_TILES {
                    return Err(bad(
                        "Область слишком большая. Приблизьте карту и скачайте меньший участок.",
                    ));
                }
            }
        }
    }
    Ok(result)
}

async fn limited(mut response: reqwest::Response, limit: usize) -> Result<Vec<u8>> {
    if !response.status().is_success() {
        return Err(unavailable());
    }
    let mut data = vec![];
    while let Some(chunk) = response.chunk().await.map_err(|_| unavailable())? {
        if data.len() + chunk.len() > limit {
            return Err(bad("Карта слишком большая. Скачайте меньший участок."));
        }
        data.extend_from_slice(&chunk);
    }
    Ok(data)
}
fn unavailable() -> ApiError {
    ApiError(
        StatusCode::BAD_GATEWAY,
        "Не удалось скачать карту. Повторите при устойчивом подключении.".into(),
    )
}

pub(crate) async fn download(Json(area): Json<Area>) -> Result<Json<Value>> {
    let coords = coordinates(&area)?;
    let _permit = DOWNLOADS.try_acquire().map_err(|_| {
        ApiError(
            StatusCode::TOO_MANY_REQUESTS,
            "Сервер уже скачивает карты. Повторите немного позже.".into(),
        )
    })?;
    tokio::time::timeout(Duration::from_secs(75), download_tiles(area, coords))
        .await
        .map_err(|_| unavailable())?
}

async fn download_tiles(area: Area, coords: Vec<(u32, u32, u32)>) -> Result<Json<Value>> {
    let client = reqwest::Client::builder().user_agent("IntaractMap/1.0 (user-initiated offline area; https://github.com/ABOKADO228/Intaract_map)")
        .timeout(Duration::from_secs(12)).redirect(reqwest::redirect::Policy::none()).build().map_err(|_|unavailable())?;
    let metadata: Value = serde_json::from_slice(
        &limited(
            client
                .get("https://tiles.openfreemap.org/planet")
                .send()
                .await
                .map_err(|_| unavailable())?,
            64 * 1024,
        )
        .await?,
    )
    .map_err(|_| unavailable())?;
    let template = metadata["tiles"][0].as_str().ok_or_else(unavailable)?;
    if !template.starts_with("https://tiles.openfreemap.org/planet/")
        || !template.ends_with("/{z}/{x}/{y}.pbf")
    {
        return Err(unavailable());
    }
    let mut tiles = serde_json::Map::new();
    let mut total = 0;
    // At most four parallel requests, bounded memory and package size.
    for group in coords.chunks(4) {
        let mut tasks = tokio::task::JoinSet::new();
        for &(z, x, y) in group {
            let client = client.clone();
            let url = template
                .replace("{z}", &z.to_string())
                .replace("{x}", &x.to_string())
                .replace("{y}", &y.to_string());
            tasks.spawn(async move {
                let data = limited(
                    client.get(url).send().await.map_err(|_| unavailable())?,
                    2 * 1024 * 1024,
                )
                .await?;
                Ok::<_, ApiError>((format!("{z}/{x}/{y}"), data))
            });
        }
        while let Some(result) = tasks.join_next().await {
            let (key, data) = result.map_err(|_| unavailable())??;
            total += data.len();
            if total > MAX_BYTES {
                return Err(bad("Карта слишком большая. Скачайте меньший участок."));
            }
            tiles.insert(key, json!(STANDARD.encode(data)));
        }
    }
    Ok(Json(
        json!({"bounds":area.bounds,"maxZoom":area.max_zoom,"tiles":tiles,"bytes":total,"attribution":"© OpenStreetMap contributors · OpenFreeMap"}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn concurrent_downloads_are_bounded_without_starting_network_requests() {
        let _all = DOWNLOADS.acquire_many(2).await.unwrap();
        let error = download(Json(Area {
            bounds: [59.92, 30.33, 59.94, 30.35],
            max_zoom: 14,
        }))
        .await
        .unwrap_err();
        assert_eq!(error.0, StatusCode::TOO_MANY_REQUESTS);
    }
    #[test]
    fn download_limits_are_enforced_before_network() {
        assert!(
            coordinates(&Area {
                bounds: [59.92, 30.33, 59.94, 30.35],
                max_zoom: 13
            })
            .is_ok()
        );
        assert!(
            coordinates(&Area {
                bounds: [-80.0, -170.0, 80.0, 170.0],
                max_zoom: 14
            })
            .is_err()
        );
        assert!(
            coordinates(&Area {
                bounds: [0.0, 0.0, 1.0, 1.0],
                max_zoom: 20
            })
            .is_err()
        );
        assert!(
            coordinates(&Area {
                bounds: [f64::NAN, 0.0, 1.0, 1.0],
                max_zoom: 1
            })
            .is_err()
        );
    }
}
