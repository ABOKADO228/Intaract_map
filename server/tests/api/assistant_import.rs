use super::*;
use std::io::{Cursor, Write};

fn upload(name: &str, data: &[u8]) -> Value {
    json!({"name":name,"data":STANDARD.encode(data)})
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
        assert_eq!(plan["rows"][1]["action"], "");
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
            assert_eq!(row["action"], "");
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
        ("folder/b.car", b"lat: 59\nlng: 30"),
        ("folder/c.car", b"no coordinates"),
    ]);
    let mut plan = preview(&app, vec![upload("wells.zip", &archive)]).await;
    assert_eq!(plan["rows"].as_array().unwrap().len(), 3);
    assert_eq!(plan["rows"][1]["previous"], json!(["row:0"]));
    assert_eq!(plan["rows"][1]["action"], "");
    assert!(plan["rows"][2]["point"]["lat"].is_null());
    assert_eq!(
        call(&app, "POST", "/ai/import/apply", plan.clone()).await.0,
        StatusCode::BAD_REQUEST
    );
    plan["rows"][1]["action"] = json!("attach");
    plan["rows"][1]["target"] = json!("row:0");
    plan["rows"][2]["action"] = json!("skip");
    let (status, bytes) = call(&app, "POST", "/ai/import/apply", plan).await;
    assert_eq!(
        status,
        StatusCode::OK,
        "{}",
        String::from_utf8_lossy(&bytes)
    );
    assert_eq!(value(&bytes)["attached"], 1);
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
    assert_eq!(plan["rows"][0]["action"], "");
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
    assert!(plan["rows"][0]["issues"].as_array().unwrap().is_empty());
    assert_eq!(plan["rows"][0]["matches"][0]["id"], "existing");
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
