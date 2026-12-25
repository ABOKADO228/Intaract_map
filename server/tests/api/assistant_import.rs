use super::*;
use std::io::{Cursor, Write};

use axum::{
    Router,
    body::{Body, to_bytes},
    http::Request,
    routing::post,
};
use sea_orm::{ConnectOptions, Database};
use tower::ServiceExt;

async fn app(_token: Option<String>) -> Router {
    let mut options = ConnectOptions::new("sqlite::memory:");
    options.max_connections(1).sqlx_logging(false);
    let db = Database::connect(options).await.unwrap();
    crate::migrate(&db).await.unwrap();
    let provider = Router::new().route("/chat/completions", post(|Json(body): Json<Value>| async move {
        let user: Value = serde_json::from_str(body["messages"].as_array().unwrap().last().unwrap()["content"].as_str().unwrap()).unwrap();
        assert_eq!(user["mode"], "import");
        let prompt = user["prompt"].as_str().unwrap();
        let content = prompt.split("ДАННЫЕ ФАЙЛА:\n").nth(1).unwrap();
        let summary: Value = serde_json::from_str(content).unwrap_or(Value::Null);
        let metadata = summary["metadata"].as_array().map(|lines| lines.iter().map(|v| v.as_str().unwrap()).collect::<Vec<_>>().join("\n"));
        if metadata.is_some() {
            assert!(content.len() < 24000);
            assert!(!content.contains("987654321"), "Raw curves reached the provider");
        }
        let content = metadata.as_deref().unwrap_or(content);
        let content = content.strip_prefix("comments: ").unwrap_or(content);
        if content == "provider-error" { return (StatusCode::SERVICE_UNAVAILABLE, Json(json!({"error":"private-provider-body"}))); }
        if content == "provider-invalid" { return (StatusCode::OK, Json(json!({"choices":[{"finish_reason":"stop","message":{"content":"not json"}}]}))); }
        let point = if let Ok(raw) = serde_json::from_str::<Value>(content) {
            let mut selected = json!({});
            for field in ["lat","lng","name","deep","filters","debit","comments"] { selected[field]=raw[field].clone(); }
            selected
        } else if content == "lat: 9\nlng: 8" {
            json!({"name":"Ответ провайдера","lat":1,"lng":2,"deep":"45"})
        } else if content.contains("Посёлок: Петровское") {
            assert!(content.contains("Глубина: 130 м"));
            assert!(content.contains("Фильтры: 110–125 м"));
            assert_eq!(summary["measured_depth_range"]["max"], 125.0);
            assert_eq!(summary["measured_depth_range"]["samples"], 10001);
            json!({"name":"Петровское, скв. 2418","lat":0,"lng":30.34,"deep":"130","filters":"110–125 м"})
        } else if content.contains("Широта: 0") {
            json!({"name":"A","lat":0,"lng":30.34,"deep":"120"})
        } else if content.contains("59.93") || content.contains("59,93") {
            json!({"name":"A","lat":59.93,"lng":30.34,"deep":if content.contains("200") {"200"} else if content.contains("150") {"150"} else {"120"}})
        } else if content.contains("lat: 1\nlng: 2") {
            json!({"name":"AI A","lat":1,"lng":2})
        } else if content.contains("lat: 3\nlng: 4") {
            json!({"name":"AI B","lat":3,"lng":4})
        } else if content == "lat: 59\nlng: 30" || content == "lat: 59\nlng: 30\ncomments: second" {
            json!({"name":null,"lat":59,"lng":30})
        } else {
            json!({"name":null,"lat":null,"lng":null})
        };
        let response = json!({"answer":"Проверьте данные ИИ; неизвестные координаты требуют уточнения.","points":[point]});
        (StatusCode::OK, Json(json!({"choices":[{"finish_reason":"stop","message":{"content":response.to_string()}}]})))
    }));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, provider).await.unwrap();
    });
    crate::app::router_with_assistant(
        AppState {
            db,
            token: Some("test-password".into()),
        },
        Arc::new(crate::assistant::Assistant::for_test(format!(
            "http://{address}"
        ))),
    )
}
async fn call(app: &Router, method: &str, path: &str, mut body: Value) -> (StatusCode, Vec<u8>) {
    if path == "/ai/import/preview" && body.get("api_key").is_none() {
        body["api_key"] = json!("test-key");
        body["model"] = json!("test-model");
    }
    let request = Request::builder()
        .method(method)
        .uri(path)
        .header("Content-Type", "application/json")
        .header("Authorization", "Bearer test-password")
        .body(Body::from(body.to_string()))
        .unwrap();
    let response = app.clone().oneshot(request).await.unwrap();
    (
        response.status(),
        to_bytes(response.into_body(), 64 * 1024 * 1024)
            .await
            .unwrap()
            .to_vec(),
    )
}
fn value(bytes: &[u8]) -> Value {
    serde_json::from_slice(bytes).unwrap()
}
fn point(id: &str) -> Value {
    json!({"id":id,"lat":59.93,"lng":30.34,"name":"Well","color":"invalid","fileNames":[]})
}

#[tokio::test]
async fn summarized_import_requires_key_and_valid_provider_response_without_writing() {
    let app = app(None).await;
    for key in [Value::Null, json!(" ")] {
        let (status, bytes) = call(
            &app,
            "POST",
            "/ai/import/preview",
            json!({"api_key":key,"files":[upload("a.car",b"lat: 1\nlng: 2")]}),
        )
        .await;
        assert_eq!(status, StatusCode::BAD_REQUEST);
        assert!(
            value(&bytes)["error"]
                .as_str()
                .unwrap()
                .contains("API-ключ")
        );
    }
    for content in ["provider-error", "provider-invalid"] {
        let (status, bytes) = call(
            &app,
            "POST",
            "/ai/import/preview",
            json!({"files":[upload("a.car",format!("comments: {content}").as_bytes())]}),
        )
        .await;
        assert_eq!(status, StatusCode::BAD_GATEWAY);
        assert!(!String::from_utf8_lossy(&bytes).contains("private-provider-body"));
    }
    let (status, bytes) = call(
        &app,
        "POST",
        "/ai/import/preview",
        json!({"files":[upload("a.car",&vec![b'a';48001])]}),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let plan = value(&bytes);
    assert!(plan["rows"][0]["point"]["lat"].is_null());
    assert!(!plan["warnings"].as_array().unwrap().is_empty());
    assert!(
        value(&call(&app, "GET", "/points", Value::Null).await.1)
            .as_array()
            .unwrap()
            .is_empty()
    );
}

fn upload(name: &str, data: &[u8]) -> Value {
    json!({"name":name,"data":STANDARD.encode(data)})
}

#[tokio::test]
async fn large_car_sends_only_summary_and_retains_original_attachment_after_confirmation() {
    let app = app(None).await;
    let raw = format!(
        "№ скв 2418\nПосёлок: Петровское\nШирота: 0\nДолгота: 30,34\nГлубина: 130 м\nГлубина Гамма\n{}125 987654321\nФильтры: 110–125 м",
        "1 987654321\n".repeat(10000)
    );
    let (encoded, _, _) = encoding_rs::WINDOWS_1251.encode(&raw);
    assert!(encoded.len() > 48000);
    let plan = preview(&app, vec![upload("2418.петровское.car", &encoded)]).await;
    assert_eq!(plan["rows"][0]["point"]["name"], "Петровское");
    assert!(plan["rows"][0]["point"]["comments"].is_null());
    assert_eq!(plan["rows"][0]["point"]["color"], "#ffa502");
    assert_eq!(plan["rows"][0]["point"]["deep"], "130");
    assert_eq!(plan["rows"][0]["point"]["filters"], "110–125 м");
    assert!(
        value(&call(&app, "GET", "/points", Value::Null).await.1)
            .as_array()
            .unwrap()
            .is_empty()
    );
    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    assert_eq!(
        value(&bytes)["points"][0]["fileNames"],
        json!(["2418.петровское.car"])
    );
    assert_eq!(
        call(&app, "GET", "/files/2418.петровское.car", Value::Null)
            .await
            .1,
        encoded.as_ref()
    );
}
fn zip(entries: &[(&str, &[u8])]) -> Vec<u8> {
    let mut archive = zip::ZipWriter::new(Cursor::new(vec![]));
    for (name, data) in entries {
        archive
            .start_file(*name, zip::write::SimpleFileOptions::default())
            .unwrap();
        archive.write_all(data).unwrap();
    }
    archive.finish().unwrap().into_inner()
}
fn archive_sample(name: &str) -> Value {
    let samples: Value = serde_json::from_str(include_str!("../fixtures/archives.json")).unwrap();
    json!({"name":name,"data":samples[name]})
}

#[tokio::test]
async fn rar_and_sevenz_read_nested_unicode_measurements_and_ask_about_duplicates() {
    for extension in ["rar", "7z"] {
        let app = app(None).await;
        let sample = archive_sample(&format!("measurements.{extension}"));
        let mut plan = preview(&app, vec![sample.clone()]).await;
        assert_eq!(plan["rows"].as_array().unwrap().len(), 2);
        assert_eq!(plan["rows"][1]["previous"], json!(["row:0"]));
        assert_eq!(plan["rows"][1]["action"], "attach");
        assert_eq!(plan["rows"][1]["target"], "row:0");
        let sources: Vec<_> = plan["rows"]
            .as_array()
            .unwrap()
            .iter()
            .map(|r| r["source"].as_str().unwrap())
            .collect();
        assert!(
            sources
                .iter()
                .any(|name| name.ends_with("nested/скважина.car")),
            "{sources:?}"
        );
        assert!(
            value(&call(&app, "GET", "/points", Value::Null).await.1)
                .as_array()
                .unwrap()
                .is_empty()
        );
        plan["rows"][1]["action"] = json!("attach");
        plan["rows"][1]["target"] = json!("row:0");
        let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan.clone()).await;
        assert_eq!(
            status,
            StatusCode::OK,
            "{extension}: {}",
            String::from_utf8_lossy(&bytes)
        );
        assert_eq!(value(&bytes)["created"], 1);
        assert_eq!(value(&bytes)["attached"], 1);
        assert_eq!(
            value(&bytes)["points"][0]["fileNames"]
                .as_array()
                .unwrap()
                .len(),
            2
        );
        assert_eq!(
            value(&call(&app, "POST", "/ai/import/apply", plan).await.1),
            value(&bytes)
        );
        let again = preview(&app, vec![sample]).await;
        for row in again["rows"].as_array().unwrap() {
            assert_eq!(row["action"], "skip");
            assert!(!row["matches"].as_array().unwrap().is_empty());
        }
    }
}

#[tokio::test]
async fn rar_and_sevenz_structured_archives_preserve_point_fields_and_file_bytes() {
    for extension in ["rar", "7z"] {
        let app = app(None).await;
        let mut sample = archive_sample(&format!("points.{extension}"));
        sample["name"] = json!(format!("POINTS.{}", extension.to_uppercase()));
        let plan = preview(&app, vec![sample]).await;
        assert_eq!(plan["rows"].as_array().unwrap().len(), 1);
        assert_eq!(plan["rows"][0]["point"]["deep"], "90");
        let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
        assert_eq!(
            status,
            StatusCode::OK,
            "{extension}: {}",
            String::from_utf8_lossy(&bytes)
        );
        assert_eq!(value(&bytes)["points"][0]["fileNames"], json!(["a.car"]));
        assert_eq!(
            call(&app, "GET", "/files/a.car", Value::Null).await.1,
            b"attachment bytes"
        );
    }
}

#[tokio::test]
async fn new_archive_formats_reject_corruption_encryption_traversal_and_excessive_expansion() {
    let app = app(None).await;
    for extension in ["rar", "7z"] {
        for kind in ["encrypted", "oversized"] {
            let sample = archive_sample(&format!("{kind}.{extension}"));
            let (status, bytes) = call(
                &app,
                "POST",
                "/ai/import/preview",
                json!({"files":[sample]}),
            )
            .await;
            assert_eq!(
                status,
                StatusCode::BAD_REQUEST,
                "{kind}.{extension}: {}",
                String::from_utf8_lossy(&bytes)
            );
            if kind == "oversized" {
                assert!(value(&bytes)["error"].as_str().unwrap().contains("24 MiB"));
            }
        }
        assert_eq!(
            call(
                &app,
                "POST",
                "/ai/import/preview",
                json!({"files":[upload(&format!("bad.{extension}"),b"broken archive")]})
            )
            .await
            .0,
            StatusCode::BAD_REQUEST
        );
    }
    assert_eq!(
        call(
            &app,
            "POST",
            "/ai/import/preview",
            json!({"files":[archive_sample("traversal.7z")]})
        )
        .await
        .0,
        StatusCode::BAD_REQUEST
    );
    assert!(
        value(&call(&app, "GET", "/points", Value::Null).await.1)
            .as_array()
            .unwrap()
            .is_empty()
    );
}
async fn preview(app: &Router, files: Vec<Value>) -> Value {
    let (status, bytes) = call(app, "POST", "/ai/import/preview", json!({"files":files})).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    value(&bytes)
}

#[tokio::test]
async fn car_preview_does_not_write_and_confirmed_retry_is_idempotent() {
    let app = app(None).await;
    let data = "№ скв A\nШирота: 0\nДолгота: 30,34\nГлубина: 120";
    let (cp1251, _, _) = encoding_rs::WINDOWS_1251.encode(data);
    let plan = preview(&app, vec![upload("well.car", &cp1251)]).await;
    assert_eq!(plan["rows"][0]["point"]["lat"], 0.0);
    assert_eq!(plan["rows"][0]["point"]["name"], "A");
    assert_eq!(plan["rows"][0]["action"], "create");
    let (_, bytes) = call(&app, "GET", "/points", Value::Null).await;
    assert!(value(&bytes).as_array().unwrap().is_empty());
    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan.clone()).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    let saved = value(&bytes);
    assert_eq!(saved["created"], 1);
    assert_eq!(saved["points"][0]["fileNames"][0], "well.car");
    let (_, file) = call(&app, "GET", "/files/well.car", Value::Null).await;
    assert_eq!(file, cp1251.as_ref());
    let (status, retried) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(value(&retried), saved);
    let (_, bytes) = call(&app, "GET", "/points", Value::Null).await;
    assert_eq!(value(&bytes).as_array().unwrap().len(), 1);
}

#[tokio::test]
async fn missing_coordinates_and_duplicate_rows_require_decisions_then_attach() {
    let app = app(None).await;
    let archive = zip(&[
        ("folder/a.car", b"lat: 59\nlng: 30"),
        ("folder/b.car", b"lat: 59\nlng: 30\ncomments: second"),
        ("folder/b_same.car", b"lat: 59\nlng: 30"),
        ("folder/c.car", b"no coordinates"),
    ]);
    let mut plan = preview(&app, vec![upload("wells.zip", &archive)]).await;
    assert_eq!(plan["rows"].as_array().unwrap().len(), 4);
    assert_eq!(plan["rows"][0]["action"], "create");
    assert_eq!(plan["rows"][1]["previous"], json!(["row:0"]));
    assert_eq!(plan["rows"][1]["action"], "attach");
    assert_eq!(plan["rows"][1]["target"], "row:0");
    assert_eq!(plan["rows"][2]["action"], "skip");
    assert!(plan["rows"][3]["point"]["lat"].is_null());
    assert_eq!(plan["rows"][3]["action"], "");
    assert_eq!(
        call(&app, "POST", "/ai/import/apply", plan.clone()).await.0,
        StatusCode::BAD_REQUEST
    );
    plan["rows"][3]["action"] = json!("skip");
    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    assert_eq!(value(&bytes)["created"], 1);
    assert_eq!(value(&bytes)["attached"], 1);
    assert_eq!(value(&bytes)["skipped"], 2);
    assert_eq!(
        value(&bytes)["points"][0]["fileNames"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    let (_, points) = call(&app, "GET", "/points", Value::Null).await;
    assert_eq!(value(&points).as_array().unwrap().len(), 1);
}

#[tokio::test]
async fn existing_duplicate_supports_update_attach_and_concurrent_edit_detection() {
    let app = app(None).await;
    call(&app, "POST", "/points", point("existing")).await;
    let mut plan = preview(
        &app,
        vec![upload("a.car", b"lat: 59.93\nlng: 30.34\ndepth: 200")],
    )
    .await;
    assert_eq!(plan["rows"][0]["matches"][0]["id"], "existing");
    assert_eq!(plan["rows"][0]["action"], "attach");
    assert_eq!(plan["rows"][0]["target"], "existing");
    plan["rows"][0]["action"] = json!("update");
    plan["rows"][0]["target"] = json!("existing");
    let mut changed = point("existing");
    changed["comments"] = json!("Another device");
    call(&app, "PUT", "/points/existing", changed).await;
    assert_eq!(
        call(&app, "POST", "/ai/import/apply", plan).await.0,
        StatusCode::CONFLICT
    );
    let mut plan = preview(
        &app,
        vec![upload("a.car", b"lat: 59.93\nlng: 30.34\ndepth: 200")],
    )
    .await;
    plan["rows"][0]["action"] = json!("update");
    plan["rows"][0]["target"] = json!("existing");
    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(value(&bytes)["updated"], 1);
    assert_eq!(value(&bytes)["points"][0]["deep"], "200");
    let mut plan = preview(&app, vec![upload("no-coords.car", b"unknown")]).await;
    // Unknown files can be attached after the user supplies coordinates/name to find a target.
    plan["rows"][0]["action"] = json!("skip");
    assert_eq!(
        call(&app, "POST", "/ai/import/apply", plan).await.0,
        StatusCode::OK
    );
    let mut plan = preview(
        &app,
        vec![upload("other-name.car", b"lat: 59.93\nlng: 30.34")],
    )
    .await;
    plan["rows"][0]["action"] = json!("attach");
    plan["rows"][0]["target"] = json!("existing");
    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(value(&bytes)["attached"], 1);
    assert_eq!(value(&bytes)["points"][0]["deep"], "200");
}

#[tokio::test]
async fn gddf_archive_uses_attachments_without_creating_extra_measurement_points() {
    let app = app(None).await;
    let mut p = point("old-id");
    p["fileNames"] = json!(["a.car", "missing.pdf"]);
    let gddf = json!({"format":"GDDF","version":1,"points":[p]}).to_string();
    let archive = zip(&[
        ("export/points.gddf", gddf.as_bytes()),
        ("export/files/a.car", b"lat: 1\nlng: 2"),
    ]);
    let mut plan = preview(&app, vec![upload("points.zip", &archive)]).await;
    assert_eq!(plan["rows"].as_array().unwrap().len(), 1);
    assert!(
        plan["rows"][0]["issues"][0]
            .as_str()
            .unwrap()
            .contains("missing.pdf")
    );
    plan["rows"][0]["action"] = json!("create");
    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(value(&bytes)["points"][0]["fileNames"], json!(["a.car"]));
}

#[tokio::test]
async fn zip_traversal_corruption_limits_and_unknown_formats_are_rejected() {
    let app = app(None).await;
    for file in [
        upload("bad.zip", b"corrupted"),
        upload("bad.zip", &zip(&[("../escape.car", b"lat: 1\nlng: 2")])),
        upload("points.rar", b"rar"),
    ] {
        let (status, bytes) =
            call(&app, "POST", "/ai/import/preview", json!({"files":[file]})).await;
        assert_eq!(
            status,
            StatusCode::BAD_REQUEST,
            "{}",
            String::from_utf8_lossy(&bytes)
        );
    }
    let oversized = vec![0u8; 24 * 1024 * 1024 + 1];
    let mut writer = zip::ZipWriter::new(Cursor::new(vec![]));
    writer
        .start_file(
            "big.car",
            zip::write::SimpleFileOptions::default()
                .compression_method(zip::CompressionMethod::Deflated),
        )
        .unwrap();
    writer.write_all(&oversized).unwrap();
    let compressed = writer.finish().unwrap().into_inner();
    assert_eq!(
        call(
            &app,
            "POST",
            "/ai/import/preview",
            json!({"files":[upload("big.zip",&compressed)]})
        )
        .await
        .0,
        StatusCode::BAD_REQUEST
    );
    for data in [
        "garbage",
        "lat: 59\nlng: 30\nlat: 60\nlng: 31",
        "Широта 59° 30'\nДолгота 30° 20'",
    ] {
        let plan = preview(&app, vec![upload("unresolved.car", data.as_bytes())]).await;
        assert!(plan["rows"][0]["point"]["lat"].is_null());
        assert_eq!(plan["rows"][0]["action"], "");
    }
}

#[tokio::test]
async fn invalid_later_row_rolls_back_points_and_files_and_filename_collisions_keep_original() {
    let app = app(None).await;
    call(
        &app,
        "POST",
        "/files",
        json!({"name":"a.car","data":STANDARD.encode(b"original")}),
    )
    .await;
    let mut plan = preview(
        &app,
        vec![
            upload("a.car", b"lat: 1\nlng: 2"),
            upload("b.car", b"lat: 3\nlng: 4"),
        ],
    )
    .await;
    assert!(!plan["rows"][0]["issues"].as_array().unwrap().is_empty());
    plan["rows"][0]["action"] = json!("create");
    plan["rows"][1]["point"]["lat"] = json!(999);
    assert_eq!(
        call(&app, "POST", "/ai/import/apply", plan.clone()).await.0,
        StatusCode::BAD_REQUEST
    );
    let (_, bytes) = call(&app, "GET", "/points", Value::Null).await;
    assert!(value(&bytes).as_array().unwrap().is_empty());
    assert_eq!(
        call(&app, "GET", "/files/b.car", Value::Null).await.0,
        StatusCode::NOT_FOUND
    );
    plan["rows"][1]["point"]["lat"] = json!(3);
    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    assert_eq!(value(&bytes)["created"], 2);
    assert_eq!(
        call(&app, "GET", "/files/a.car", Value::Null).await.1,
        b"original"
    );
}

#[tokio::test]
async fn new_duplicate_since_preview_is_reported_without_writes() {
    let app = app(None).await;
    let plan = preview(&app, vec![upload("a.car", b"lat: 59.93\nlng: 30.34")]).await;
    call(&app, "POST", "/points", point("concurrent")).await;
    assert_eq!(
        call(&app, "POST", "/ai/import/apply", plan).await.0,
        StatusCode::CONFLICT
    );
    let (_, bytes) = call(&app, "GET", "/points", Value::Null).await;
    assert_eq!(value(&bytes).as_array().unwrap().len(), 1);
}

#[tokio::test]
async fn recheck_preserves_coordinate_edits_and_finds_target_by_name() {
    let app = app(None).await;
    call(&app, "POST", "/points", point("existing")).await;
    let mut plan = preview(&app, vec![upload("unknown.car", b"no coordinates")]).await;
    plan["rows"][0]["point"]["name"] = json!("Well");
    plan["rows"][0]["point"]["lat"] = json!(0);
    plan["rows"][0]["point"]["lng"] = json!(10);
    let (status, bytes) = call(&app, "POST", "/ai/import/review", plan).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    let mut plan = value(&bytes);
    assert_eq!(plan["rows"][0]["point"]["lat"], 0);
    assert_eq!(plan["rows"][0]["matches"][0]["id"], "existing");
    assert_eq!(plan["rows"][0]["action"], "attach");
    assert_eq!(plan["rows"][0]["target"], "existing");
    plan["rows"][0]["action"] = json!("attach");
    plan["rows"][0]["target"] = json!("existing");
    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(value(&bytes)["attached"], 1);
    assert_eq!(value(&bytes)["points"][0]["lat"], 59.93);
}

#[tokio::test]
async fn legacy_archive_is_previewed_before_writes_and_keeps_primary_attachment() {
    let source = app(None).await;
    call(&source, "POST", "/files", upload("a.car", b"original file")).await;
    let mut p = point("legacy-id");
    p["fileNames"] = json!(["a.car"]);
    p["deep"] = json!("123");
    call(&source, "POST", "/points", p).await;
    let (status, bytes) = call(&source, "GET", "/archives/legacy/export", Value::Null).await;
    assert_eq!(status, StatusCode::OK);
    let export = value(&bytes);
    let data = STANDARD
        .decode(export["database"].as_str().unwrap())
        .unwrap();
    let archive = zip(&[
        ("bundle/data.db", &data),
        ("bundle/files/a.car", b"original file"),
    ]);
    let destination = app(None).await;
    let plan = preview(&destination, vec![upload("legacy.zip", &archive)]).await;
    assert_eq!(plan["rows"].as_array().unwrap().len(), 1);
    assert_eq!(plan["rows"][0]["point"]["deep"], "123");
    assert!(
        value(&call(&destination, "GET", "/points", Value::Null).await.1)
            .as_array()
            .unwrap()
            .is_empty()
    );
    let (status, bytes) = call(&destination, "POST", "/ai/import/apply", plan).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    assert_eq!(value(&bytes)["points"][0]["fileName"], "a.car");
}

#[tokio::test]
async fn extracted_fields_come_only_from_ai_even_when_local_labels_would_disagree() {
    let app = app(None).await;
    let plan = preview(
        &app,
        vec![upload("filename-is-not-the-name.car", b"lat: 9\nlng: 8")],
    )
    .await;
    assert_eq!(plan["rows"][0]["point"]["name"], "Ответ провайдера");
    assert_eq!(plan["rows"][0]["point"]["lat"], 1.0);
    assert_eq!(plan["rows"][0]["point"]["lng"], 2.0);
    let unknown = preview(&app, vec![upload("do-not-invent-a-name.car", b"unknown")]).await;
    assert!(unknown["rows"][0]["point"]["name"].is_null());
    assert!(unknown["rows"][0]["point"]["lat"].is_null());
    assert!(
        value(&call(&app, "GET", "/points", Value::Null).await.1)
            .as_array()
            .unwrap()
            .is_empty()
    );
}

#[tokio::test]
async fn geocoder_fills_missing_coordinates_by_settlement_name_with_explicit_review() {
    use axum::routing::get;
    let mut options = ConnectOptions::new("sqlite::memory:");
    options.max_connections(1).sqlx_logging(false);
    let db = Database::connect(options).await.unwrap();
    crate::migrate(&db).await.unwrap();

    let mock = Router::new()
        .route(
            "/chat/completions",
            post(|Json(body): Json<Value>| async move {
                let user: Value = serde_json::from_str(
                    body["messages"]
                        .as_array()
                        .unwrap()
                        .last()
                        .unwrap()["content"]
                        .as_str()
                        .unwrap(),
                )
                .unwrap();
                let content = if user["mode"] == "import" {
                    json!({
                        "answer": "Координаты в файле не указаны.",
                        "points": [{"name": "пос. Лужки, скв. 007", "lat": null, "lng": null, "deep": "45"}]
                    })
                } else {
                    json!({
                        "answer": "Предлагаю добавить скважину.",
                        "points": [{"name": "Лужки", "lat": null, "lng": null, "deep": "45"}]
                    })
                };
                Json(json!({"choices":[{"finish_reason":"stop","message":{"content":content.to_string()}}]}))
            }),
        )
        .route(
            "/search",
            get(|| async {
                Json(json!([
                    {
                        "lat": "59.048462",
                        "lon": "30.104521",
                        "category": "place",
                        "display_name": "Лужки, Лужский район, Ленинградская область, Россия",
                        "importance": 0.4
                    }
                ]))
            }),
        );
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, mock).await.unwrap();
    });

    let app = crate::app::router_with_assistant(
        AppState {
            db,
            token: Some("test-password".into()),
        },
        Arc::new(crate::assistant::Assistant::for_test_with_geocoder(
            format!("http://{addr}"),
            crate::geocoder::Geocoder::for_test(format!("http://{addr}/search")),
        )),
    );

    // Seed one existing point in Leningrad Oblast for region bias.
    let (s, _) = call(&app, "POST", "/points", point("seed")).await;
    assert_eq!(s, StatusCode::OK);

    // 1. File import without coords -> geocoded + review warning + requires explicit action.
    let plan = preview(
        &app,
        vec![upload(
            "007_060416_лужки_01п.car",
            "Участок работ 007_060416_лужки\nГлубина: 45 м".as_bytes(),
        )],
    )
    .await;
    assert_eq!(plan["rows"][0]["point"]["lat"], 59.048462);
    assert_eq!(plan["rows"][0]["point"]["lng"], 30.104521);
    assert_eq!(plan["rows"][0]["action"], "create");
    assert!(
        plan["rows"][0]["issues"][0]
            .as_str()
            .unwrap()
            .contains("Координаты определены приблизительно")
    );
    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    assert_eq!(value(&bytes)["created"], 1);

    // 2. Chat create mode without coords -> geocoded + review note in answer.
    let (status, bytes) = call(
        &app,
        "POST",
        "/ai/chat",
        json!({"prompt": "Добавь скважину в Лужки глубина 45", "mode": "create", "api_key": "test-key", "model": "test-model"}),
    )
    .await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    let chat = value(&bytes);
    assert_eq!(chat["points"][0]["lat"], 59.048462);
    assert_eq!(chat["points"][0]["lng"], 30.104521);
    assert!(
        chat["answer"]
            .as_str()
            .unwrap()
            .contains("Координаты определены приблизительно")
    );
}

#[tokio::test]
async fn only_car_measurement_format_is_supported_gis_and_las_are_rejected() {
    let app = app(None).await;
    for filename in ["sample.gis", "sample.las"] {
        let (status, bytes) = call(
            &app,
            "POST",
            "/ai/import/preview",
            json!({"files":[upload(filename, b"lat: 59.93\nlng: 30.34")]}),
        )
        .await;
        assert_eq!(status, StatusCode::BAD_REQUEST, "{filename}");
        assert!(value(&bytes)["error"].as_str().unwrap().contains("CAR"));
    }
}

#[tokio::test]
async fn recursive_car_archive_auto_attaches_missing_skips_already_attached_and_reports_totals() {
    let app = app(None).await;
    call(
        &app,
        "POST",
        "/files",
        upload("already.car", b"lat: 59.93\nlng: 30.34"),
    )
    .await;
    let mut existing = point("existing-well");
    existing["fileNames"] = json!(["already.car"]);
    call(&app, "POST", "/points", existing).await;

    let archive = zip(&[
        ("dir1/sub/already.car", b"lat: 59.93\nlng: 30.34"),
        (
            "dir1/sub2/new_for_existing.car",
            b"lat: 59.93\nlng: 30.34\ndepth: 150",
        ),
        ("dir2/deep/brand_new.car", b"lat: 3\nlng: 4"),
    ]);
    let plan = preview(&app, vec![upload("folders.zip", &archive)]).await;
    assert_eq!(plan["rows"].as_array().unwrap().len(), 3);
    assert_eq!(plan["rows"][0]["action"], "skip");
    assert_eq!(plan["rows"][1]["action"], "attach");
    assert_eq!(plan["rows"][1]["target"], "existing-well");
    assert_eq!(plan["rows"][2]["action"], "create");

    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    let report = value(&bytes);
    assert_eq!(report["total"], 3);
    assert_eq!(report["created"], 1);
    assert_eq!(report["updated"], 0);
    assert_eq!(report["attached"], 1);
    assert_eq!(report["updated_points"], 1);
    assert_eq!(report["skipped"], 1);

    let plan2 = preview(&app, vec![upload("folders.zip", &archive)]).await;
    for row in plan2["rows"].as_array().unwrap() {
        assert_eq!(row["action"], "skip");
    }
    let (status2, bytes2) = call(&app, "POST", "/ai/import/apply", plan2).await;
    assert_eq!(status2, StatusCode::OK);
    let report2 = value(&bytes2);
    assert_eq!(report2["created"], 0);
    assert_eq!(report2["attached"], 0);
    assert_eq!(report2["updated_points"], 0);
    assert_eq!(report2["skipped"], 3);
}

#[tokio::test]
async fn ai_rejects_hallucinated_out_of_lo_coords_and_never_places_settlements_outside_lo() {
    use axum::routing::get;
    let mut options = ConnectOptions::new("sqlite::memory:");
    options.max_connections(1).sqlx_logging(false);
    let db = Database::connect(options).await.unwrap();
    crate::migrate(&db).await.unwrap();

    let mock = Router::new()
        .route(
            "/chat/completions",
            post(|Json(body): Json<Value>| async move {
                let user: Value = serde_json::from_str(
                    body["messages"]
                        .as_array()
                        .unwrap()
                        .last()
                        .unwrap()["content"]
                        .as_str()
                        .unwrap(),
                )
                .unwrap();
                let prompt = user["prompt"].as_str().unwrap_or("");
                let content = if prompt.contains("Несуществующий") {
                    // Hallucinated Mogilev, Belarus coordinates
                    json!({
                        "answer": "Предлагаю добавить точку.",
                        "points": [{"name": "Несуществующий", "lat": 53.90, "lng": 30.33, "deep": "171.96"}]
                    })
                } else {
                    // Hallucinated Mogilev, Belarus coordinates for Надежда (which DOES exist in LO)
                    json!({
                        "answer": "Предлагаю добавить скважину.",
                        "points": [{"name": "Надежда", "lat": 53.90, "lng": 30.33, "deep": "171.96"}]
                    })
                };
                Json(json!({"choices":[{"finish_reason":"stop","message":{"content":content.to_string()}}]}))
            }),
        )
        .route(
            "/search",
            get(|axum::extract::Query(params): axum::extract::Query<std::collections::HashMap<String, String>>| async move {
                let q = params.get("q").map(String::as_str).unwrap_or("");
                if q.contains("Надежда") {
                    Json(json!([
                        {
                            "lat": "53.900000",
                            "lon": "30.330000",
                            "category": "place",
                            "display_name": "Надежда, Могилёвская область, Беларусь",
                            "address": { "country_code": "by", "state": "Могилёвская область" }
                        },
                        {
                            "lat": "59.821100",
                            "lon": "30.614200",
                            "category": "landuse",
                            "display_name": "СНТ Надежда, Всеволожский район, Ленинградская область, Россия",
                            "address": { "country_code": "ru", "state": "Ленинградская область" }
                        }
                    ]))
                } else {
                    Json(json!([
                        {
                            "lat": "53.900000",
                            "lon": "30.330000",
                            "category": "place",
                            "display_name": "Несуществующий, Могилёвская область, Беларусь",
                            "address": { "country_code": "by", "state": "Могилёвская область" }
                        }
                    ]))
                }
            }),
        );
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, mock).await.unwrap();
    });

    let app = crate::app::router_with_assistant(
        AppState {
            db,
            token: Some("test-password".into()),
        },
        Arc::new(crate::assistant::Assistant::for_test_with_geocoder(
            format!("http://{addr}"),
            crate::geocoder::Geocoder::for_test(format!("http://{addr}/search")),
        )),
    );

    // 1. Hallucinated Belarus coords get discarded and re-geocoded strictly inside LO.
    let (status, bytes) = call(
        &app,
        "POST",
        "/ai/chat",
        json!({"prompt": "Добавь скважину Надежда глубина 171.96", "mode": "create", "api_key": "test-key", "model": "test-model"}),
    )
    .await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    let chat = value(&bytes);
    assert_eq!(chat["points"].as_array().unwrap().len(), 1);
    assert_eq!(chat["points"][0]["lat"], 59.8211);
    assert_eq!(chat["points"][0]["lng"], 30.6142);

    // 2. If only Belarus hit exists, NO point is proposed at all.
    let (status2, bytes2) = call(
        &app,
        "POST",
        "/ai/chat",
        json!({"prompt": "Добавь скважину Несуществующий глубина 171.96", "mode": "create", "api_key": "test-key", "model": "test-model"}),
    )
    .await;
    assert_eq!(
        status2,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes2)
    );
    let chat2 = value(&bytes2);
    assert!(chat2["points"].as_array().unwrap().is_empty());
    assert!(
        chat2["answer"]
            .as_str()
            .unwrap()
            .contains("Ленинградской области")
    );
}
