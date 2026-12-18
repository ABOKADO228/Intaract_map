use super::*;
use crate::{AppState, migrate, router};
use axum::{
    body::{Body, to_bytes},
    http::{Request, StatusCode},
};
use serde_json::{Value, json};
use tower::ServiceExt;

async fn target() -> DatabaseConnection {
    let mut options = ConnectOptions::new("sqlite::memory:");
    options.max_connections(1).sqlx_logging(false);
    let db = Database::connect(options).await.unwrap();
    migrate(&db).await.unwrap();
    db
}

async fn fixture() -> LegacyBundle {
    let temp = tempfile::tempdir().unwrap();
    let path = temp.path().join("data.db");
    let mut options = ConnectOptions::new(format!(
        "sqlite://{}?mode=rwc",
        path.to_string_lossy().replace('\\', "/")
    ));
    options.max_connections(1).sqlx_logging(false);
    let db = Database::connect(options).await.unwrap();
    db.get_schema_builder()
        .register(old_point::Entity)
        .register(attachment::Entity)
        .sync(&db)
        .await
        .unwrap();
    for (id, lat, name) in [("a", 59.93, "Скважина А"), ("b", 60.01, "Скважина Б")]
    {
        old_point::ActiveModel {
            id: Set(id.into()),
            lat: Set(Some(lat)),
            lng: Set(Some(30.34)),
            name: Set(Some(name.into())),
            deep: Set(Some("100.5".into())),
            filters: Set(None),
            debit: Set(Some("7".into())),
            comments: Set(Some("строка 1\nстрока 2".into())),
            color: Set(Some("#ff4757".into())),
            file_name: Set(Some("первый.txt".into())),
        }
        .insert(&db)
        .await
        .unwrap();
        // Primary filename differs from attachment order, and is duplicated there.
        for file in ["second.bin", "первый.txt", "second.bin"] {
            attachment::ActiveModel {
                point_id: Set(id.into()),
                file_name: Set(file.into()),
                ..Default::default()
            }
            .insert(&db)
            .await
            .unwrap();
        }
    }
    db.close().await.unwrap();
    LegacyBundle {
        database: STANDARD.encode(std::fs::read(path).unwrap()),
        files: BTreeMap::from([
            ("первый.txt".into(), STANDARD.encode("Привет")),
            ("second.bin".into(), STANDARD.encode([0, 255, 1, 2])),
        ]),
        points_count: 2,
    }
}

#[tokio::test]
async fn legacy_round_trip_preserves_fields_primary_order_shared_files_and_retry() {
    let db = target().await;
    let source = fixture().await;
    let first = import_bundle(&db, source).await.unwrap();
    assert_eq!(
        (first.imported, first.files_imported, first.skipped),
        (2, 2, 0)
    );
    assert_eq!(first.points[0].file_names, ["первый.txt", "second.bin"]);
    assert_eq!(first.points[0].name.as_deref(), Some("Скважина А"));
    assert_eq!(first.points[0].deep.as_deref(), Some("100.5"));
    assert_eq!(first.points[0].filters, None);
    assert_eq!(
        first.points[0].comments.as_deref(),
        Some("строка 1\nстрока 2")
    );
    let exported = export_bundle(&db).await.unwrap();
    assert_eq!(exported.points_count, 2);
    assert_eq!(exported.files, fixture().await.files);
    let db2 = target().await;
    let second = import_bundle(&db2, exported).await.unwrap();
    assert_eq!(
        serde_json::to_value(first.points).unwrap(),
        serde_json::to_value(second.points).unwrap()
    );
    let repeat = import_bundle(&db, fixture().await).await.unwrap();
    assert_eq!(
        (repeat.imported, repeat.skipped, repeat.files_imported),
        (0, 2, 0)
    );
}

#[tokio::test]
async fn legacy_reader_leaves_source_database_unchanged() {
    let temp = tempfile::tempdir().unwrap();
    let path = temp.path().join("data.db");
    let bytes = STANDARD.decode(fixture().await.database).unwrap();
    std::fs::write(&path, &bytes).unwrap();
    let source = legacy_db(&path).await.unwrap();
    assert_eq!(read_points(&source).await.unwrap().len(), 2);
    source.close().await.unwrap();
    assert_eq!(digest(&std::fs::read(path).unwrap()), digest(&bytes));
}

#[tokio::test]
async fn missing_attachment_rolls_back_points_and_files() {
    let db = target().await;
    let mut bundle = fixture().await;
    bundle.files.remove("second.bin");
    let error = import_bundle(&db, bundle).await.err().unwrap();
    assert_eq!(error.0, StatusCode::BAD_REQUEST);
    assert!(error.1.contains("second.bin"));
    assert!(point::Entity::find().all(&db).await.unwrap().is_empty());
    assert!(file::Entity::find().all(&db).await.unwrap().is_empty());
}

#[tokio::test]
async fn collision_renames_shared_file_without_changing_existing_bytes() {
    let db = target().await;
    file::ActiveModel {
        name: Set("первый.txt".into()),
        data: Set(b"existing".to_vec()),
        sha256: Set(digest(b"existing")),
    }
    .insert(&db)
    .await
    .unwrap();
    let report = import_bundle(&db, fixture().await).await.unwrap();
    assert_eq!(report.files_imported, 2);
    let renamed = &report.points[0].file_names[0];
    assert_ne!(renamed, "первый.txt");
    assert_eq!(&report.points[1].file_names[0], renamed);
    assert_eq!(
        file::Entity::find_by_id("первый.txt")
            .one(&db)
            .await
            .unwrap()
            .unwrap()
            .data,
        b"existing"
    );
    assert_eq!(
        file::Entity::find_by_id(renamed)
            .one(&db)
            .await
            .unwrap()
            .unwrap()
            .data,
        "Привет".as_bytes()
    );
}

#[tokio::test]
async fn natural_duplicates_are_skipped_before_file_writes() {
    let db = target().await;
    let existing: Point = serde_json::from_value(json!({"id":"other-id", "lat":59.93, "lng":30.34,
        "name":"  СКВАЖИНА А  "}))
    .unwrap();
    existing.active().insert(&db).await.unwrap();
    let report = import_bundle(&db, fixture().await).await.unwrap();
    assert_eq!((report.imported, report.skipped), (1, 1));
    assert_eq!(report.points[0].id, "b");
    let repeat = import_bundle(&db, fixture().await).await.unwrap();
    assert_eq!(
        (repeat.imported, repeat.skipped, repeat.files_imported),
        (0, 2, 0)
    );
}

async fn request(
    db: &DatabaseConnection,
    method: &str,
    path: &str,
    payload: Value,
) -> (StatusCode, Value) {
    let app = router(AppState {
        db: db.clone(),
        token: Some("test-password".into()),
    });
    let response = app
        .oneshot(
            Request::builder()
                .method(method)
                .uri(path)
                .header("Content-Type", "application/json")
                .header("Authorization", "Bearer test-password")
                .body(Body::from(payload.to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    let status = response.status();
    let bytes = to_bytes(response.into_body(), 1024 * 1024).await.unwrap();
    (status, serde_json::from_slice(&bytes).unwrap())
}

#[tokio::test]
async fn archive_routes_validate_and_round_trip() {
    let db = target().await;
    let input = serde_json::to_value(fixture().await).unwrap();
    let (status, report) = request(&db, "POST", "/archives/legacy/import", input).await;
    assert_eq!(status, StatusCode::OK, "{report}");
    assert_eq!(report["imported"], 2);
    let (status, output) = request(&db, "GET", "/archives/legacy/export", Value::Null).await;
    assert_eq!(status, StatusCode::OK, "{output}");
    assert_eq!(output["points_count"], 2);
    let mut invalid = output.clone();
    invalid["database"] = json!(STANDARD.encode("not sqlite"));
    assert_eq!(
        request(&db, "POST", "/archives/legacy/import", invalid)
            .await
            .0,
        StatusCode::BAD_REQUEST
    );
    let mut unsafe_file = output.clone();
    unsafe_file["files"]["../escape"] = json!(STANDARD.encode("bad"));
    assert_eq!(
        request(&db, "POST", "/archives/legacy/import", unsafe_file)
            .await
            .0,
        StatusCode::BAD_REQUEST
    );
    let db2 = target().await;
    assert_eq!(
        request(&db2, "POST", "/archives/legacy/import", output)
            .await
            .1["imported"],
        2
    );
}

#[tokio::test]
async fn empty_legacy_archive_and_missing_server_file_are_explicit() {
    let db = target().await;
    let bundle = export_bundle(&db).await.unwrap();
    assert_eq!(bundle.points_count, 0);
    assert_eq!(import_bundle(&db, bundle).await.unwrap().imported, 0);
    let point: Point = serde_json::from_value(json!({"id":"missing", "lat":1, "lng":2,
        "fileNames":["absent.txt"]}))
    .unwrap();
    point.active().insert(&db).await.unwrap();
    assert!(
        export_bundle(&db)
            .await
            .err()
            .unwrap()
            .1
            .contains("absent.txt")
    );
}
