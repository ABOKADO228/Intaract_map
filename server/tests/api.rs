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
    assert_eq!(status["mcp_endpoint"], "/mcp");
    assert_eq!(status["mcp_tools"], true);
    assert_eq!(status.as_object().unwrap().len(), 5);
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
        "/ai/actions/apply",
        "/ai/import/preview",
        "/ai/import/review",
        "/ai/import/apply",
        "/mcp",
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

#[tokio::test]
async fn mcp_protocol_full_crud_search_analytics_attachments_and_resources() {
    let app = app(None).await;

    // 1. initialize, notification, ping, tools/list, resources/list
    let (status, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let init = value(&body);
    assert_eq!(init["result"]["serverInfo"]["name"], "intaract-map-server");
    assert!(init["result"]["capabilities"]["tools"].is_object());

    let (status, _) = call(
        &app,
        "POST",
        "/mcp",
        json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
    )
    .await;
    assert_eq!(status, StatusCode::ACCEPTED);

    let (status, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let tool_names: Vec<String> = value(&body)["result"]["tools"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["name"].as_str().unwrap().to_string())
        .collect();
    for expected in [
        "list_points",
        "get_point",
        "search_points",
        "analyze_points",
        "geocode_place",
        "read_attachment",
        "show_points",
        "create_point",
        "update_point",
        "recolor_points",
        "delete_point",
    ] {
        assert!(
            tool_names.iter().any(|n| n == expected),
            "missing {expected}"
        );
    }

    // 2. create_point via MCP
    let (_, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "create_point",
                "arguments": {
                    "name": "Лужки скв. 1",
                    "lat": 59.05,
                    "lng": 30.10,
                    "deep": "45 м",
                    "debit": "3.5",
                    "comments": "Основная скважина",
                    "color": "#4361ee"
                }
            }
        }),
    )
    .await;
    let res = value(&body)["result"].clone();
    assert_eq!(res["isError"], false);
    let id1 = res["structuredContent"]["created"]["id"]
        .as_str()
        .unwrap()
        .to_string();

    // Upload a .car attachment and create a second point referencing it
    let car_text =
        "Участок работ: Вишневка\n№ скв.: 2037\nГлубина Гамма\nм мкР/ч\n0.0 10.0\n80.5 14.2\n";
    let (status, file_body) = call(
        &app,
        "POST",
        "/files",
        json!({"name": "vishnevka.car", "data": STANDARD.encode(car_text.as_bytes())}),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let uploaded_name = value(&file_body)["name"].as_str().unwrap().to_string();
    let mut pt2 = point("p2");
    pt2["name"] = json!("Вишневка скв. 2037");
    pt2["lat"] = json!(59.10);
    pt2["lng"] = json!(30.15);
    pt2["deep"] = json!("80.5 м");
    pt2["color"] = json!("#2ed573");
    pt2["fileName"] = json!(uploaded_name.clone());
    pt2["fileNames"] = json!([uploaded_name.clone()]);
    assert_eq!(call(&app, "POST", "/points", pt2).await.0, StatusCode::OK);

    // 3. list_points with filters, get_point, search_points (text + radius), read_attachment, show_points, analyze_points
    let (_, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": { "name": "list_points", "arguments": { "min_depth": 50.0, "has_attachments": true } }
        }),
    )
    .await;
    let list_res = &value(&body)["result"]["structuredContent"];
    assert_eq!(list_res["matched"], 1);
    assert_eq!(list_res["points"][0]["id"], "p2");

    let (_, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({
            "jsonrpc": "2.0", "id": 5, "method": "tools/call",
            "params": { "name": "search_points", "arguments": { "near_lat": 59.05, "near_lng": 30.10, "radius_km": 20.0 } }
        }),
    )
    .await;
    let search_res = &value(&body)["result"]["structuredContent"];
    assert_eq!(search_res["total_matched"], 2);
    assert_eq!(search_res["points"][0]["id"], id1);

    let (_, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({
            "jsonrpc": "2.0", "id": 6, "method": "tools/call",
            "params": { "name": "read_attachment", "arguments": { "point_id": "p2" } }
        }),
    )
    .await;
    let att = &value(&body)["result"]["structuredContent"];
    assert_eq!(att["kind"], "car");
    assert_eq!(att["car"]["summary"]["measured_depth_range"]["max"], 80.5);

    let (_, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": { "name": "analyze_points", "arguments": {} }
        }),
    )
    .await;
    let stats = &value(&body)["result"]["structuredContent"];
    assert_eq!(stats["total_points"], 2);
    assert_eq!(stats["with_attachments"], 1);
    assert_eq!(stats["depth_stats"]["min_m"], 45.0);
    assert_eq!(stats["depth_stats"]["max_m"], 80.5);

    let (_, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({
            "jsonrpc": "2.0", "id": 8, "method": "tools/call",
            "params": { "name": "show_points", "arguments": { "point_ids": [id1.clone(), "p2"] } }
        }),
    )
    .await;
    let shown = &value(&body)["result"]["structuredContent"];
    assert_eq!(shown["shown_count"], 2);
    assert_eq!(shown["focus_ids"].as_array().unwrap().len(), 2);

    // 4. update_point, recolor_points, resources/read, delete_point (and orphan attachment cleanup)
    let (_, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({
            "jsonrpc": "2.0", "id": 9, "method": "tools/call",
            "params": { "name": "update_point", "arguments": { "point_id": id1.clone(), "deep": "52 м" } }
        }),
    )
    .await;
    assert_eq!(
        value(&body)["result"]["structuredContent"]["updated"]["deep"],
        "52 м"
    );

    let (_, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({
            "jsonrpc": "2.0", "id": 10, "method": "tools/call",
            "params": { "name": "recolor_points", "arguments": { "point_ids": [id1.clone(), "p2"], "color": "#ff4757" } }
        }),
    )
    .await;
    assert_eq!(
        value(&body)["result"]["structuredContent"]["recolored_count"],
        2
    );

    let (_, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({
            "jsonrpc": "2.0", "id": 11, "method": "resources/read",
            "params": { "uri": "map://stats" }
        }),
    )
    .await;
    assert_eq!(value(&body)["result"]["contents"][0]["uri"], "map://stats");

    let (_, body) = call(
        &app,
        "POST",
        "/mcp",
        json!({
            "jsonrpc": "2.0", "id": 12, "method": "tools/call",
            "params": { "name": "delete_point", "arguments": { "point_id": "p2" } }
        }),
    )
    .await;
    assert_eq!(value(&body)["result"]["isError"], false);
    assert_eq!(
        call(&app, "GET", &format!("/files/{uploaded_name}"), Value::Null)
            .await
            .0,
        StatusCode::NOT_FOUND
    );
}

#[tokio::test]
async fn ai_actions_apply_is_transactional_and_rolls_back_on_error() {
    let app = app(None).await;
    assert_eq!(
        call(&app, "POST", "/points", point("p1")).await.0,
        StatusCode::OK
    );
    assert_eq!(
        call(&app, "POST", "/points", point("p2")).await.0,
        StatusCode::OK
    );

    // Invalid second action must roll back the first action completely.
    let (status, _) = call(
        &app,
        "POST",
        "/ai/actions/apply",
        json!({
            "actions": [
                {
                    "type": "update",
                    "point_id": "p1",
                    "patch": { "deep": "99 м" },
                    "summary": "Обновить p1"
                },
                {
                    "type": "delete",
                    "point_id": "does-not-exist",
                    "summary": "Удалить несуществующую"
                }
            ]
        }),
    )
    .await;
    assert_eq!(status, StatusCode::BAD_REQUEST);
    let (_, pts) = call(&app, "GET", "/points", Value::Null).await;
    let list = value(&pts);
    assert_eq!(list.as_array().unwrap().len(), 2);
    assert_eq!(list[0]["deep"], Value::Null);

    // Valid mixed batch: create + update + recolor + delete in one transaction.
    let (status, res_body) = call(
        &app,
        "POST",
        "/ai/actions/apply",
        json!({
            "actions": [
                {
                    "type": "create",
                    "point": { "id": "p3", "lat": 59.5, "lng": 30.5, "name": "Новая" },
                    "summary": "Добавить Новая"
                },
                {
                    "type": "update",
                    "point_id": "p1",
                    "patch": { "deep": "75 м", "comments": "Обновлено" },
                    "summary": "Обновить p1"
                },
                {
                    "type": "recolor",
                    "point_ids": ["p1"],
                    "color": "#ff4757",
                    "summary": "Перекрасить p1"
                },
                {
                    "type": "delete",
                    "point_id": "p2",
                    "summary": "Удалить p2"
                }
            ]
        }),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let res = value(&res_body);
    assert_eq!(res["created"].as_array().unwrap().len(), 1);
    assert_eq!(res["updated"].as_array().unwrap().len(), 1);
    assert_eq!(res["recolored"].as_array().unwrap().len(), 1);
    assert_eq!(res["deleted"].as_array().unwrap().len(), 1);
    assert!(res["summary"].as_str().unwrap().contains("создано: 1"));
    assert!(res["summary"].as_str().unwrap().contains("удалено: 1"));
}
