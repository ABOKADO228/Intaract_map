use axum::{
    Router,
    body::{Body, to_bytes},
    http::{Request, StatusCode},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use intaract_map_server::{AppState, digest, migrate, router};
use sea_orm::{ConnectOptions, Database};
use serde_json::{Value, json};
use tower::ServiceExt;

#[path = "api/assistant_import.rs"]
mod assistant_import;

async fn app(token: Option<String>) -> Router {
    let mut options = ConnectOptions::new("sqlite::memory:");
    options.max_connections(1).sqlx_logging(false);
    let db = Database::connect(options).await.unwrap();
    migrate(&db).await.unwrap();
    migrate(&db).await.unwrap(); // Schema synchronization is idempotent and ORM-only.
    router(AppState {
        db,
        token: Some(token.unwrap_or_else(|| "test-password".into())),
    })
}
async fn call(app: &Router, method: &str, path: &str, body: Value) -> (StatusCode, Vec<u8>) {
    let request = Request::builder()
        .method(method)
        .uri(path)
        .header("Content-Type", "application/json")
        .header("Authorization", "Bearer test-password")
        .body(Body::from(body.to_string()))
        .unwrap();
    let response = app.clone().oneshot(request).await.unwrap();
    let status = response.status();
    (
        status,
        to_bytes(response.into_body(), 64 * 1024 * 1024)
            .await
            .unwrap()
            .to_vec(),
    )
}
fn point(id: &str) -> Value {
    json!({"id":id,"lat":59.93,"lng":30.34,"name":"Well","color":"invalid","fileNames":[]})
}
fn value(bytes: &[u8]) -> Value {
    serde_json::from_slice(bytes).unwrap()
}

#[tokio::test]
async fn offline_sync_retries_and_conflicts_preserve_both_versions() {
    let app = app(None).await;
    let change =
        json!({"id":"op-create","point_id":"offline-a","base":null,"point":point("offline-a")});
    let (status, first) = call(&app, "POST", "/sync", change.clone()).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(value(&first)["status"], "applied");
    // A lost response can be replayed after another client has edited the point.
    let base = value(&first)["current"].clone();
    let mut other = base.clone();
    other["name"] = json!("Other device");
    assert_eq!(
        call(&app, "PUT", "/points/offline-a", other.clone())
            .await
            .0,
        StatusCode::OK
    );
    assert_eq!(
        value(&call(&app, "POST", "/sync", change.clone()).await.1),
        value(&first)
    );
    let mut local = base.clone();
    local["deep"] = json!("120");
    let conflict = json!({"id":"op-edit","point_id":"offline-a","base":base,"point":local});
    let (status, response) = call(&app, "POST", "/sync", conflict).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(
        value(&response),
        json!({"status":"conflict","current":other})
    );
    // Explicit conflict resolution rebases on the displayed remote version.
    let resolved = json!({"id":"op-resolve","point_id":"offline-a","base":other,"point":local});
    assert_eq!(
        value(&call(&app, "POST", "/sync", resolved).await.1)["status"],
        "applied"
    );
    let deletion = json!({"id":"op-delete","point_id":"offline-a","base":local,"point":null});
    assert_eq!(
        value(&call(&app, "POST", "/sync", deletion.clone()).await.1)["status"],
        "applied"
    );
    assert_eq!(
        value(&call(&app, "POST", "/sync", deletion).await.1)["status"],
        "applied"
    );
    assert_eq!(
        value(&call(&app, "GET", "/points", Value::Null).await.1),
        json!([])
    );
    let mut reused = change;
    reused["point"]["name"] = json!("Different payload");
    assert_eq!(
        call(&app, "POST", "/sync", reused).await.0,
        StatusCode::BAD_REQUEST
    );
}

#[tokio::test]
async fn assistant_routes_require_auth_and_cors_preflight_accepts_auth_header() {
    let app = app(Some("secret".into())).await;
    for (method, path, body) in [
        ("GET", "/ai/status", json!(null)),
        (
            "POST",
            "/ai/chat",
            json!({"prompt":"A;1;2","mode":"create"}),
        ),
    ] {
        assert_eq!(
            call(&app, method, path, body).await.0,
            StatusCode::UNAUTHORIZED
        );
    }
    let response = app
        .clone()
        .oneshot(
            Request::builder()
                .method("OPTIONS")
                .uri("/ai/chat")
                .header("Origin", "http://localhost:5173")
                .header("Access-Control-Request-Method", "POST")
                .header(
                    "Access-Control-Request-Headers",
                    "authorization,content-type",
                )
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    assert_eq!(
        response.headers()["access-control-allow-origin"],
        "http://localhost:5173"
    );
    let response = app
        .oneshot(
            Request::builder()
                .uri("/ai/status")
                .header("Authorization", "Bearer secret")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    let bytes = to_bytes(response.into_body(), 1024).await.unwrap();
    let status: Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(status["requires_user_key"], true);
    assert_eq!(status.as_object().unwrap().len(), 3);
    assert!(status.get("api_key").is_none());
}

#[tokio::test]
async fn point_crud_and_color_updates() {
    let app = app(None).await;
    let (status, result) = call(&app, "POST", "/points", point("a")).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(value(&result)["color"], "#4361ee");
    let mut edited = point("a");
    edited["name"] = json!("Edited");
    assert_eq!(
        call(&app, "PUT", "/points/a", edited).await.0,
        StatusCode::OK
    );
    assert_eq!(
        call(
            &app,
            "POST",
            "/points/colors",
            json!({"a":"#ff4757","unknown":"bad"})
        )
        .await
        .0,
        StatusCode::OK
    );
    let (_, bytes) = call(&app, "GET", "/points", Value::Null).await;
    assert_eq!(value(&bytes)[0]["name"], "Edited");
    assert_eq!(value(&bytes)[0]["color"], "#ff4757");
    assert_eq!(
        call(&app, "DELETE", "/points/a", Value::Null).await.0,
        StatusCode::NO_CONTENT
    );
    assert_eq!(
        call(&app, "PUT", "/points/a", point("a")).await.0,
        StatusCode::NOT_FOUND
    );
}

#[tokio::test]
async fn import_is_validated_atomic_and_idempotent() {
    let app = app(None).await;
    let mut invalid = point("invalid");
    invalid["lat"] = json!(91);
    assert_eq!(
        call(&app, "POST", "/points/import", json!([point("a"), invalid]))
            .await
            .0,
        StatusCode::BAD_REQUEST
    );
    assert_eq!(
        value(&call(&app, "GET", "/points", Value::Null).await.1),
        json!([])
    );
    let (_, first) = call(
        &app,
        "POST",
        "/points/import",
        json!([point("a"), point("b")]),
    )
    .await;
    assert_eq!(value(&first)["points"].as_array().unwrap().len(), 1);
    let (_, second) = call(&app, "POST", "/points/import", json!([point("a")])).await;
    assert_eq!(value(&second)["points"], json!([]));
}

#[tokio::test]
async fn files_are_centralized_collision_safe_and_shared() {
    let app = app(None).await;
    let (_, first) = call(
        &app,
        "POST",
        "/files",
        json!({"name":"report.txt","data":STANDARD.encode(b"one")}),
    )
    .await;
    assert_eq!(value(&first)["name"], "report.txt");
    let (_, second) = call(
        &app,
        "POST",
        "/files",
        json!({"name":"report.txt","data":STANDARD.encode(b"two")}),
    )
    .await;
    assert_ne!(value(&second)["name"], "report.txt");
    assert_eq!(
        call(&app, "GET", "/files/report.txt", Value::Null).await.1,
        b"one"
    );
    let mut a = point("a");
    a["fileNames"] = json!(["report.txt"]);
    let mut b = point("b");
    b["fileNames"] = json!(["report.txt"]);
    call(&app, "POST", "/points", a).await;
    call(&app, "POST", "/points", b).await;
    call(&app, "DELETE", "/points/a", Value::Null).await;
    assert_eq!(
        call(&app, "GET", "/files/report.txt", Value::Null).await.0,
        StatusCode::OK
    );
    call(&app, "DELETE", "/points/b", Value::Null).await;
    assert_eq!(
        call(&app, "GET", "/files/report.txt", Value::Null).await.0,
        StatusCode::NOT_FOUND
    );
    assert_eq!(
        call(
            &app,
            "POST",
            "/files",
            json!({"name":"../unsafe","data":""})
        )
        .await
        .0,
        StatusCode::BAD_REQUEST
    );
}

#[tokio::test]
async fn tiles_and_tilesets_round_trip_through_orm() {
    let app = app(None).await;
    let url = "https://example.test/1/1/1.png";
    assert_eq!(
        call(
            &app,
            "POST",
            "/tiles",
            json!({"url":url,"data":STANDARD.encode(b"png")})
        )
        .await
        .0,
        StatusCode::NO_CONTENT
    );
    assert_eq!(
        value(
            &call(&app, "POST", "/tiles/cached", json!([url, "missing"]))
                .await
                .1
        ),
        json!([url])
    );
    assert_eq!(
        call(
            &app,
            "GET",
            &format!("/tiles/{}", digest(url.as_bytes())),
            Value::Null
        )
        .await
        .1,
        b"png"
    );
    call(
        &app,
        "POST",
        "/tilesets",
        json!({"name":"Area","bounds":[0,0,1,1],"min_zoom":1,"max_zoom":2}),
    )
    .await;
    let stats = value(&call(&app, "GET", "/tiles/stats", Value::Null).await.1);
    assert_eq!(stats["total_tiles"], 1);
    assert_eq!(stats["tilesets"]["Area"]["max_zoom"], 2);
    assert_eq!(
        value(
            &call(
                &app,
                "POST",
                "/tilesets/remove",
                json!({"name":"Area","urls":[url]})
            )
            .await
            .1
        )["removed_tiles"],
        1
    );
    assert_eq!(
        value(&call(&app, "GET", "/tiles/stats", Value::Null).await.1)["total_tiles"],
        0
    );
}

#[tokio::test]
async fn token_is_enforced() {
    let app = app(Some("test-token".into())).await;
    assert_eq!(
        call(&app, "GET", "/health", Value::Null).await.0,
        StatusCode::UNAUTHORIZED
    );
    let request = Request::builder()
        .uri("/health")
        .header("Authorization", "Bearer test-token")
        .body(Body::empty())
        .unwrap();
    assert_eq!(app.oneshot(request).await.unwrap().status(), StatusCode::OK);
}

#[tokio::test]
async fn every_resource_rejects_missing_or_wrong_password_before_handlers() {
    let app = app(Some("correct-password".into())).await;
    for path in [
        "/health",
        "/points",
        "/files/private.txt",
        "/tiles/private",
        "/tilesets",
        "/ai/status",
        "/archives/legacy/export",
    ] {
        for header in [None, Some("Bearer wrong"), Some("Basic malformed!")] {
            let mut request = Request::builder().uri(path);
            if let Some(header) = header {
                request = request.header("Authorization", header);
            }
            let response = app
                .clone()
                .oneshot(request.body(Body::empty()).unwrap())
                .await
                .unwrap();
            assert_eq!(response.status(), StatusCode::UNAUTHORIZED, "{path}");
        }
    }
    for path in [
        "/points",
        "/points/import",
        "/files",
        "/ai/chat",
        "/ai/import/preview",
        "/ai/import/review",
        "/ai/import/apply",
        "/tiles",
        "/tilesets",
        "/archives/legacy/import",
        "/sync",
        "/offline/package",
    ] {
        let response = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(path)
                    .header("Content-Type", "application/json")
                    .body(Body::from("invalid JSON"))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::UNAUTHORIZED, "{path}");
    }
}

#[tokio::test]
async fn unicode_password_authenticates_and_unconfigured_router_is_closed() {
    let app = app(Some("пароль: с пробелами 🔑".into())).await;
    let authorization = format!("Basic {}", STANDARD.encode("map:пароль: с пробелами 🔑"));
    let response = app
        .oneshot(
            Request::builder()
                .uri("/health")
                .header("Authorization", authorization)
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    let db = Database::connect("sqlite::memory:").await.unwrap();
    let closed = router(AppState { db, token: None });
    assert_eq!(
        closed
            .oneshot(
                Request::builder()
                    .uri("/health")
                    .body(Body::empty())
                    .unwrap()
            )
            .await
            .unwrap()
            .status(),
        StatusCode::UNAUTHORIZED
    );
}
