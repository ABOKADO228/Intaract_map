use axum::{
    Router,
    body::{Body, to_bytes},
    http::{Request, StatusCode},
};
use intaract_map_server::{
    AppState,
    entities::{account, server_auth, session},
    migrate, router,
};
use sea_orm::{ActiveModelTrait, ConnectOptions, Database, DatabaseConnection, EntityTrait, Set};
use serde_json::{Value, json};
use tower::ServiceExt;

static TEST_LOCK: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(1);

async fn setup() -> (Router, DatabaseConnection) {
    let mut options = ConnectOptions::new("sqlite::memory:");
    options.max_connections(1).sqlx_logging(false);
    let db = Database::connect(options).await.unwrap();
    migrate(&db).await.unwrap();
    migrate(&db).await.unwrap();
    (
        router(AppState {
            db: db.clone(),
            token: Some("server-old".into()),
        }),
        db,
    )
}
async fn call(
    app: &Router,
    method: &str,
    path: &str,
    token: Option<&str>,
    body: Value,
) -> (StatusCode, Value) {
    let mut builder = Request::builder()
        .method(method)
        .uri(path)
        .header("Content-Type", "application/json");
    if let Some(token) = token {
        builder = builder.header("Authorization", format!("Bearer {token}"));
    }
    let response = app
        .clone()
        .oneshot(builder.body(Body::from(body.to_string())).unwrap())
        .await
        .unwrap();
    let status = response.status();
    let bytes = to_bytes(response.into_body(), 1024 * 1024).await.unwrap();
    (
        status,
        serde_json::from_slice(&bytes).unwrap_or(Value::Null),
    )
}
async fn login(app: &Router, mode: &str, login: &str, password: &str) -> String {
    let (status, body) = call(
        app,
        "POST",
        "/auth/login",
        None,
        json!({"mode":mode,"login":login,"password":password}),
    )
    .await;
    assert_eq!(status, StatusCode::OK, "{body}");
    body["token"].as_str().unwrap().into()
}
async fn create(app: &Router, root: &str, login: &str, role: &str) -> String {
    let (status, body) = call(
        app,
        "POST",
        "/auth/users",
        Some(root),
        json!({"login":login,"password":"пароль: с пробелами 🔑","role":role}),
    )
    .await;
    assert_eq!(status, StatusCode::CREATED, "{body}");
    assert!(body.get("password_hash").is_none());
    body["id"].as_str().unwrap().into()
}

#[tokio::test]
async fn deletion_revokes_every_session_and_recreated_login_does_not_restore_them() {
    let _guard = TEST_LOCK.acquire().await.unwrap();
    let (app, db) = setup().await;
    let root = login(&app, "internal", "", "server-old").await;
    let id = create(&app, &root, "Alice", "worker").await;
    let a = login(&app, "user", "ALICE", "пароль: с пробелами 🔑").await;
    let b = login(&app, "user", "alice", "пароль: с пробелами 🔑").await;
    assert_ne!(a, b);
    for token in [&a, &b] {
        assert_eq!(
            call(&app, "GET", "/points", Some(token), Value::Null)
                .await
                .0,
            StatusCode::OK
        );
    }
    let stored = account::Entity::find_by_id(&id)
        .one(&db)
        .await
        .unwrap()
        .unwrap();
    assert!(stored.password_hash.starts_with("$argon2id$"));
    let sessions = session::Entity::find().all(&db).await.unwrap();
    assert!(
        sessions
            .iter()
            .all(|s| s.token_hash != a && s.token_hash != b)
    );
    assert_eq!(
        call(
            &app,
            "DELETE",
            &format!("/auth/users/{id}"),
            Some(&root),
            Value::Null
        )
        .await
        .0,
        StatusCode::OK
    );
    for token in [&a, &b] {
        for path in [
            "/auth/me",
            "/health",
            "/points",
            "/files/anything",
            "/ai/status",
        ] {
            assert_eq!(
                call(&app, "GET", path, Some(token), Value::Null).await.0,
                StatusCode::UNAUTHORIZED
            );
        }
    }
    assert_eq!(
        call(
            &app,
            "POST",
            "/auth/login",
            None,
            json!({"mode":"user","login":"alice","password":"пароль: с пробелами 🔑"})
        )
        .await
        .0,
        StatusCode::UNAUTHORIZED
    );
    let new_id = create(&app, &root, "alice", "worker").await;
    assert_ne!(new_id, id);
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&a), Value::Null).await.0,
        StatusCode::UNAUTHORIZED
    );
}

#[tokio::test]
async fn server_checks_roles_on_every_request_and_only_internal_changes_server_password() {
    let _guard = TEST_LOCK.acquire().await.unwrap();
    let (app, _) = setup().await;
    let root = login(&app, "internal", "", "server-old").await;
    let id = create(&app, &root, "manager", "worker").await;
    let worker = login(&app, "user", "manager", "пароль: с пробелами 🔑").await;
    for (method, path, body) in [
        ("GET", "/auth/users".into(), Value::Null),
        (
            "POST",
            "/auth/users".into(),
            json!({"login":"intruder","password":"p","role":"admin"}),
        ),
        ("PUT", format!("/auth/users/{id}"), json!({"role":"admin"})),
        ("DELETE", format!("/auth/users/{id}"), Value::Null),
        (
            "PUT",
            "/auth/server-password".into(),
            json!({"current_password":"server-old","new_password":"new"}),
        ),
    ] {
        assert_eq!(
            call(&app, method, &path, Some(&worker), body).await.0,
            StatusCode::FORBIDDEN
        );
    }
    assert_eq!(
        call(
            &app,
            "PUT",
            &format!("/auth/users/{id}"),
            Some(&root),
            json!({"role":"admin"})
        )
        .await
        .0,
        StatusCode::OK
    );
    assert_eq!(
        call(&app, "GET", "/auth/users", Some(&worker), Value::Null)
            .await
            .0,
        StatusCode::OK
    );
    create(&app, &worker, "managed-worker", "worker").await;
    assert_eq!(
        call(
            &app,
            "PUT",
            "/auth/server-password",
            Some(&worker),
            json!({"current_password":"server-old","new_password":"new"})
        )
        .await
        .0,
        StatusCode::FORBIDDEN
    );
    assert_eq!(
        call(
            &app,
            "PUT",
            &format!("/auth/users/{id}"),
            Some(&root),
            json!({"role":"worker"})
        )
        .await
        .0,
        StatusCode::OK
    );
    assert_eq!(
        call(&app, "GET", "/auth/users", Some(&worker), Value::Null)
            .await
            .0,
        StatusCode::FORBIDDEN
    );
    assert_eq!(
        call(
            &app,
            "DELETE",
            "/auth/users/internal",
            Some(&root),
            Value::Null
        )
        .await
        .0,
        StatusCode::FORBIDDEN
    );
}

#[tokio::test]
async fn internal_password_change_survives_restart_and_revokes_old_root_credentials_only() {
    let _guard = TEST_LOCK.acquire().await.unwrap();
    let (app, db) = setup().await;
    assert_eq!(
        call(&app, "GET", "/ready", None, Value::Null).await,
        (StatusCode::OK, json!({"status":"ok"}))
    );
    let root = login(&app, "internal", "", "server-old").await;
    let other_root = login(&app, "internal", "", "server-old").await;
    create(&app, &root, "employee", "worker").await;
    let employee = login(&app, "user", "employee", "пароль: с пробелами 🔑").await;
    for password in ["", "server-old"] {
        assert_eq!(
            call(
                &app,
                "PUT",
                "/auth/server-password",
                Some(&root),
                json!({"current_password":"server-old","new_password":password})
            )
            .await
            .0,
            StatusCode::BAD_REQUEST
        );
    }
    assert_eq!(
        call(
            &app,
            "PUT",
            "/auth/server-password",
            Some(&root),
            json!({"current_password":"wrong","new_password":"new-password"})
        )
        .await
        .0,
        StatusCode::BAD_REQUEST
    );
    assert_eq!(
        call(
            &app,
            "PUT",
            "/auth/server-password",
            Some(&root),
            json!({"current_password":"server-old","new_password":"новый пароль 🔑"})
        )
        .await
        .0,
        StatusCode::OK
    );
    let app = router(AppState {
        db: db.clone(),
        token: Some("server-old".into()),
    });
    for token in [&root, &other_root, &"server-old".into()] {
        assert_eq!(
            call(&app, "GET", "/auth/me", Some(token), Value::Null)
                .await
                .0,
            StatusCode::UNAUTHORIZED
        );
    }
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&employee), Value::Null)
            .await
            .0,
        StatusCode::OK
    );
    assert_eq!(
        call(
            &app,
            "POST",
            "/auth/login",
            None,
            json!({"mode":"internal","password":"server-old"})
        )
        .await
        .0,
        StatusCode::UNAUTHORIZED
    );
    let root = login(&app, "internal", "", "новый пароль 🔑").await;
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&root), Value::Null)
            .await
            .1["internal"],
        true
    );
    let saved = server_auth::Entity::find_by_id("internal")
        .one(&db)
        .await
        .unwrap()
        .unwrap();
    assert!(saved.password_hash.starts_with("$argon2id$"));
    assert!(!saved.password_hash.contains("новый"));
    assert_eq!(
        call(&app, "GET", "/ready", None, Value::Null).await,
        (StatusCode::OK, json!({"status":"ok"}))
    );
    assert_eq!(
        call(&app, "GET", "/health", None, Value::Null).await.0,
        StatusCode::UNAUTHORIZED
    );
    // Exercise replacement of the persisted hash as well as its initial insertion.
    assert_eq!(
        call(
            &app,
            "PUT",
            "/auth/server-password",
            Some(&root),
            json!({"current_password":"новый пароль 🔑","new_password":"second rotation"})
        )
        .await
        .0,
        StatusCode::OK
    );
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&root), Value::Null)
            .await
            .0,
        StatusCode::UNAUTHORIZED
    );
    let root = login(&app, "internal", "", "second rotation").await;
    assert_eq!(
        call(&app, "GET", "/auth/users", Some(&root), Value::Null)
            .await
            .0,
        StatusCode::OK
    );
}

#[tokio::test]
async fn logout_expiry_and_input_validation_preserve_access_boundaries() {
    let _guard = TEST_LOCK.acquire().await.unwrap();
    let (app, db) = setup().await;
    let root = login(&app, "internal", "", "server-old").await;
    for (login, role) in [
        ("internal", "admin"),
        ("bad login", "worker"),
        ("ok", "internal"),
        ("", "worker"),
    ] {
        assert_eq!(
            call(
                &app,
                "POST",
                "/auth/users",
                Some(&root),
                json!({"login":login,"password":"p","role":role})
            )
            .await
            .0,
            StatusCode::BAD_REQUEST
        );
    }
    create(&app, &root, "test", "worker").await;
    assert_eq!(
        call(
            &app,
            "POST",
            "/auth/users",
            Some(&root),
            json!({"login":"TEST","password":"p","role":"worker"})
        )
        .await
        .0,
        StatusCode::CONFLICT
    );
    for (mode, login, password) in [
        ("user", "test", "wrong"),
        ("user", "internal", "server-old"),
        ("admin", "", "server-old"),
    ] {
        assert_eq!(
            call(
                &app,
                "POST",
                "/auth/login",
                None,
                json!({"mode":mode,"login":login,"password":password})
            )
            .await
            .0,
            StatusCode::UNAUTHORIZED
        );
    }
    let a = login(&app, "user", "test", "пароль: с пробелами 🔑").await;
    let b = login(&app, "user", "test", "пароль: с пробелами 🔑").await;
    assert_eq!(
        call(&app, "POST", "/auth/logout", Some(&a), json!({}))
            .await
            .0,
        StatusCode::OK
    );
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&a), Value::Null).await.0,
        StatusCode::UNAUTHORIZED
    );
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&b), Value::Null).await.0,
        StatusCode::OK
    );
    let s = session::Entity::find_by_id(intaract_map_server::digest(b.as_bytes()))
        .one(&db)
        .await
        .unwrap()
        .unwrap();
    let mut s: session::ActiveModel = s.into();
    s.expires_at = Set(0);
    s.update(&db).await.unwrap();
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&b), Value::Null).await.0,
        StatusCode::UNAUTHORIZED
    );
    assert_eq!(
        call(&app, "GET", "/auth/users", None, Value::Null).await.0,
        StatusCode::UNAUTHORIZED
    );
}

#[tokio::test]
async fn profile_changes_require_current_password_preserve_current_session_and_revoke_others() {
    let _guard = TEST_LOCK.acquire().await.unwrap();
    let (app, _) = setup().await;
    let root = login(&app, "internal", "", "server-old").await;
    create(&app, &root, "employee", "worker").await;
    let one = login(&app, "user", "employee", "пароль: с пробелами 🔑").await;
    let two = login(&app, "user", "employee", "пароль: с пробелами 🔑").await;
    assert_eq!(
        call(
            &app,
            "PUT",
            "/auth/me",
            Some(&one),
            json!({"login":"renamed","current_password":"wrong"})
        )
        .await
        .0,
        StatusCode::BAD_REQUEST
    );
    assert_eq!(
        call(
            &app,
            "PUT",
            "/auth/me",
            Some(&one),
            json!({"login":"renamed","current_password":"пароль: с пробелами 🔑","role":"admin"})
        )
        .await
        .0,
        StatusCode::UNPROCESSABLE_ENTITY
    );
    let (status,user)=call(&app,"PUT","/auth/me",Some(&one),json!({"login":"Renamed","current_password":"пароль: с пробелами 🔑","new_password":"new password"})).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(user["login"], "renamed");
    assert_eq!(user["role"], "worker");
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&one), Value::Null)
            .await
            .0,
        StatusCode::OK
    );
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&two), Value::Null)
            .await
            .0,
        StatusCode::UNAUTHORIZED
    );
    let _ = login(&app, "user", "renamed", "new password").await;
    assert_eq!(
        call(
            &app,
            "PUT",
            "/auth/me",
            Some(&root),
            json!({"login":"root","current_password":"server-old"})
        )
        .await
        .0,
        StatusCode::FORBIDDEN
    );
}

#[tokio::test]
async fn admins_can_edit_login_password_and_role_without_changing_server_password() {
    let _guard = TEST_LOCK.acquire().await.unwrap();
    let (app, _) = setup().await;
    let root = login(&app, "internal", "", "server-old").await;
    let id = create(&app, &root, "before", "worker").await;
    let old = login(&app, "user", "before", "пароль: с пробелами 🔑").await;
    assert_eq!(
        call(
            &app,
            "PUT",
            &format!("/auth/users/{id}"),
            Some(&old),
            json!({"login":"after","password":"reset","role":"admin"})
        )
        .await
        .0,
        StatusCode::FORBIDDEN
    );
    assert_eq!(
        call(
            &app,
            "PUT",
            &format!("/auth/users/{id}"),
            Some(&root),
            json!({"login":"after","password":"reset","role":"admin"})
        )
        .await
        .0,
        StatusCode::OK
    );
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&old), Value::Null)
            .await
            .0,
        StatusCode::UNAUTHORIZED
    );
    let updated = login(&app, "user", "after", "reset").await;
    assert_eq!(
        call(&app, "GET", "/auth/users", Some(&updated), Value::Null)
            .await
            .0,
        StatusCode::OK
    );
    assert_eq!(
        call(
            &app,
            "PUT",
            "/auth/server-password",
            Some(&updated),
            json!({"current_password":"server-old","new_password":"reset"})
        )
        .await
        .0,
        StatusCode::FORBIDDEN
    );
    create(&app, &root, "occupied", "worker").await;
    assert_eq!(
        call(
            &app,
            "PUT",
            &format!("/auth/users/{id}"),
            Some(&root),
            json!({"login":"occupied","password":"must not commit"})
        )
        .await
        .0,
        StatusCode::CONFLICT
    );
    assert_eq!(
        call(&app, "GET", "/auth/me", Some(&updated), Value::Null)
            .await
            .0,
        StatusCode::OK
    );
}
