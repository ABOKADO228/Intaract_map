use crate::{
    ApiError, AppState, Result,
    entities::{account, server_auth, session},
    error::{bad, missing},
};
use argon2::{Argon2, PasswordHash, PasswordHasher, PasswordVerifier, password_hash::SaltString};
use axum::{
    Extension, Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use sea_orm::{
    ActiveModelTrait, ColumnTrait, EntityTrait, QueryFilter, QueryOrder, Set, TransactionTrait,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::time::{SystemTime, UNIX_EPOCH};
use uuid::Uuid;

const INTERNAL: &str = "internal";
static PASSWORD_JOBS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(4);
fn password_busy() -> ApiError {
    ApiError(
        StatusCode::TOO_MANY_REQUESTS,
        "Слишком много попыток. Повторите вход позже.".into(),
    )
}
fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs() as i64
}
pub(crate) fn unauthorized() -> ApiError {
    ApiError(
        StatusCode::UNAUTHORIZED,
        "Сессия завершена или неверные учётные данные. Войдите снова.".into(),
    )
}
fn forbidden() -> ApiError {
    ApiError(StatusCode::FORBIDDEN, "Недостаточно прав.".into())
}
fn internal_error() -> ApiError {
    ApiError(
        StatusCode::INTERNAL_SERVER_ERROR,
        "Не удалось обработать пароль.".into(),
    )
}

#[derive(Clone, Serialize)]
pub(crate) struct Identity {
    pub id: String,
    pub login: String,
    pub role: String,
    pub internal: bool,
}
impl Identity {
    fn root() -> Self {
        Self {
            id: INTERNAL.into(),
            login: INTERNAL.into(),
            role: "admin".into(),
            internal: true,
        }
    }
    fn user(user: account::Model) -> Self {
        Self {
            id: user.id,
            login: user.login,
            role: user.role,
            internal: false,
        }
    }
    fn admin(&self) -> Result<()> {
        if self.role == "admin" {
            Ok(())
        } else {
            Err(forbidden())
        }
    }
}
fn validate_password(password: &str) -> Result<()> {
    if password.trim().is_empty() || password.len() > 4096 || password.chars().any(char::is_control)
    {
        return Err(bad(
            "Пароль обязателен, до 4096 байт, без управляющих символов.",
        ));
    }
    Ok(())
}
async fn hash(password: String) -> Result<String> {
    let permit = PASSWORD_JOBS.try_acquire().map_err(|_| password_busy())?;
    tokio::task::spawn_blocking(move || {
        let _permit = permit;
        let salt =
            SaltString::encode_b64(Uuid::new_v4().as_bytes()).map_err(|_| internal_error())?;
        Argon2::default()
            .hash_password(password.as_bytes(), &salt)
            .map(|h| h.to_string())
            .map_err(|_| internal_error())
    })
    .await
    .map_err(|_| internal_error())?
}
async fn verify(password: String, encoded: String) -> Result<bool> {
    let permit = PASSWORD_JOBS.try_acquire().map_err(|_| password_busy())?;
    tokio::task::spawn_blocking(move || {
        let _permit = permit;
        PasswordHash::new(&encoded).is_ok_and(|h| {
            Argon2::default()
                .verify_password(password.as_bytes(), &h)
                .is_ok()
        })
    })
    .await
    .map_err(|_| internal_error())
}
async fn config(state: &AppState) -> Result<Option<server_auth::Model>> {
    Ok(server_auth::Entity::find_by_id(INTERNAL)
        .one(&state.db)
        .await?)
}
async fn version(state: &AppState) -> Result<String> {
    Ok(config(state)
        .await?
        .map(|c| c.version)
        .unwrap_or_else(|| crate::digest(state.token.as_deref().unwrap_or("").as_bytes())))
}
async fn root_password(state: &AppState, password: &str) -> Result<bool> {
    if let Some(c) = config(state).await? {
        verify(password.to_owned(), c.password_hash).await
    } else {
        Ok(state.token.as_deref().is_some_and(|p| {
            crate::auth::matches_password(
                p,
                Some(&format!(
                    "Basic {}",
                    STANDARD.encode(format!("map:{password}"))
                )),
            )
        }))
    }
}
pub(crate) async fn authenticate(state: &AppState, header: Option<&str>) -> Result<Identity> {
    let header = header.ok_or_else(unauthorized)?;
    if let Some(token) = header.strip_prefix("Bearer session.") {
        let raw = format!("session.{token}");
        let s = session::Entity::find_by_id(crate::digest(raw.as_bytes()))
            .one(&state.db)
            .await?
            .ok_or_else(unauthorized)?;
        if s.expires_at <= now() {
            return Err(unauthorized());
        }
        if s.user_id == INTERNAL {
            return if s.internal_version == version(state).await? {
                Ok(Identity::root())
            } else {
                Err(unauthorized())
            };
        }
        return account::Entity::find_by_id(s.user_id)
            .one(&state.db)
            .await?
            .map(Identity::user)
            .ok_or_else(unauthorized);
    }
    // Older clients may still use the server password, with internal privileges.
    let supplied = if let Some(basic) = header.strip_prefix("Basic ") {
        STANDARD
            .decode(basic)
            .ok()
            .and_then(|b| String::from_utf8(b).ok())
            .and_then(|s| s.strip_prefix("map:").map(str::to_owned))
    } else {
        header.strip_prefix("Bearer ").map(str::to_owned)
    };
    let supplied = supplied.ok_or_else(unauthorized)?;
    validate_password(&supplied).map_err(|_| unauthorized())?;
    if root_password(state, &supplied).await? {
        Ok(Identity::root())
    } else {
        Err(unauthorized())
    }
}

#[derive(Deserialize)]
pub(crate) struct Login {
    mode: String,
    #[serde(default)]
    login: String,
    password: String,
}
pub(crate) async fn login(
    State(state): State<AppState>,
    Json(body): Json<Login>,
) -> Result<Json<Value>> {
    validate_password(&body.password).map_err(|_| unauthorized())?;
    let internal_version = version(&state).await?;
    let identity = match body.mode.as_str() {
        "internal" if root_password(&state, &body.password).await? => Identity::root(),
        "user" => {
            let login = body.login.trim().to_lowercase();
            if login.len() > 128 {
                return Err(unauthorized());
            }
            let user = account::Entity::find()
                .filter(account::Column::Login.eq(login))
                .one(&state.db)
                .await?
                .ok_or_else(unauthorized)?;
            if !verify(body.password, user.password_hash.clone()).await? {
                return Err(unauthorized());
            }
            Identity::user(user)
        }
        _ => return Err(unauthorized()),
    };
    let token = format!(
        "session.{}{}",
        Uuid::new_v4().simple(),
        Uuid::new_v4().simple()
    );
    let expires_at = now() + 30 * 24 * 60 * 60;
    session::Entity::delete_many()
        .filter(session::Column::ExpiresAt.lte(now()))
        .exec(&state.db)
        .await?;
    session::ActiveModel {
        token_hash: Set(crate::digest(token.as_bytes())),
        user_id: Set(identity.id.clone()),
        internal_version: Set(if identity.internal {
            internal_version
        } else {
            String::new()
        }),
        expires_at: Set(expires_at),
    }
    .insert(&state.db)
    .await?;
    Ok(Json(
        json!({"token":token,"user":identity,"expires_at":expires_at}),
    ))
}
pub(crate) async fn me(Extension(identity): Extension<Identity>) -> Json<Identity> {
    Json(identity)
}
pub(crate) async fn logout(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<Json<Value>> {
    if let Some(token) = headers
        .get("Authorization")
        .and_then(|h| h.to_str().ok())
        .and_then(|h| h.strip_prefix("Bearer "))
    {
        session::Entity::delete_by_id(crate::digest(token.as_bytes()))
            .exec(&state.db)
            .await?;
    }
    Ok(Json(json!({"ok":true})))
}
pub(crate) async fn users(
    State(state): State<AppState>,
    Extension(identity): Extension<Identity>,
) -> Result<Json<Vec<Identity>>> {
    identity.admin()?;
    Ok(Json(
        account::Entity::find()
            .order_by_asc(account::Column::Login)
            .all(&state.db)
            .await?
            .into_iter()
            .map(Identity::user)
            .collect(),
    ))
}
#[derive(Deserialize)]
pub(crate) struct NewUser {
    login: String,
    password: String,
    role: String,
}
fn validate_role(role: &str) -> Result<()> {
    if matches!(role, "admin" | "worker") {
        Ok(())
    } else {
        Err(bad("Выберите роль admin или worker."))
    }
}
fn normalize_login(value: &str) -> Result<String> {
    let login = value.trim().to_lowercase();
    if login.is_empty()
        || login.len() > 128
        || login == INTERNAL
        || login.chars().any(|c| c.is_control() || c.is_whitespace())
    {
        return Err(bad(
            "Логин: до 128 байт, без пробелов; internal зарезервирован.",
        ));
    }
    Ok(login)
}
pub(crate) async fn create_user(
    State(state): State<AppState>,
    Extension(identity): Extension<Identity>,
    Json(body): Json<NewUser>,
) -> Result<(StatusCode, Json<Identity>)> {
    identity.admin()?;
    let login = normalize_login(&body.login)?;
    validate_role(&body.role)?;
    validate_password(&body.password)?;
    let user = account::ActiveModel {
        id: Set(Uuid::new_v4().to_string()),
        login: Set(login),
        password_hash: Set(hash(body.password).await?),
        role: Set(body.role),
    }
    .insert(&state.db)
    .await?;
    Ok((StatusCode::CREATED, Json(Identity::user(user))))
}
#[derive(Deserialize)]
pub(crate) struct Role {
    role: Option<String>,
    login: Option<String>,
    password: Option<String>,
}
pub(crate) async fn set_role(
    State(state): State<AppState>,
    Extension(identity): Extension<Identity>,
    Path(id): Path<String>,
    Json(body): Json<Role>,
) -> Result<Json<Value>> {
    identity.admin()?;
    if id == INTERNAL {
        return Err(forbidden());
    }
    if body.role.is_none() && body.login.is_none() && body.password.is_none() {
        return Err(bad("Укажите новые данные пользователя."));
    }
    if let Some(role) = &body.role {
        validate_role(role)?;
    }
    let login = body.login.as_deref().map(normalize_login).transpose()?;
    let password_hash = if let Some(password) = body.password {
        validate_password(&password)?;
        Some(hash(password).await?)
    } else {
        None
    };
    let user = account::Entity::find_by_id(id)
        .one(&state.db)
        .await?
        .ok_or_else(missing)?;
    let tx = state.db.begin().await?;
    let mut model = account::ActiveModel {
        ..Default::default()
    };
    if let Some(role) = body.role {
        model.role = Set(role);
    }
    if let Some(login) = login {
        model.login = Set(login);
    }
    let reset = password_hash.is_some();
    if let Some(password_hash) = password_hash {
        model.password_hash = Set(password_hash);
    }
    let changed = account::Entity::update_many()
        .set(model)
        .filter(account::Column::Id.eq(&user.id))
        .filter(account::Column::PasswordHash.eq(user.password_hash))
        .exec(&tx)
        .await?;
    if changed.rows_affected != 1 {
        return Err(ApiError(
            StatusCode::CONFLICT,
            "Учётная запись изменилась. Обновите список.".into(),
        ));
    }
    if reset {
        session::Entity::delete_many()
            .filter(session::Column::UserId.eq(&user.id))
            .exec(&tx)
            .await?;
    }
    tx.commit().await?;
    Ok(Json(json!({"ok":true})))
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ProfileChange {
    login: String,
    current_password: String,
    new_password: Option<String>,
}
pub(crate) async fn update_profile(
    State(state): State<AppState>,
    Extension(identity): Extension<Identity>,
    headers: HeaderMap,
    Json(body): Json<ProfileChange>,
) -> Result<Json<Identity>> {
    if identity.internal {
        return Err(forbidden());
    }
    let login = normalize_login(&body.login)?;
    validate_password(&body.current_password)?;
    let user = account::Entity::find_by_id(&identity.id)
        .one(&state.db)
        .await?
        .ok_or_else(unauthorized)?;
    if !verify(body.current_password, user.password_hash.clone()).await? {
        return Err(bad("Неверный текущий пароль."));
    }
    let password_hash = if let Some(password) = body.new_password {
        validate_password(&password)?;
        Some(hash(password).await?)
    } else {
        None
    };
    let tx = state.db.begin().await?;
    let mut model = account::ActiveModel {
        login: Set(login),
        ..Default::default()
    };
    let reset = password_hash.is_some();
    if let Some(password_hash) = password_hash {
        model.password_hash = Set(password_hash);
    }
    let changed = account::Entity::update_many()
        .set(model)
        .filter(account::Column::Id.eq(&identity.id))
        .filter(account::Column::PasswordHash.eq(user.password_hash))
        .exec(&tx)
        .await?;
    if changed.rows_affected != 1 {
        return Err(ApiError(
            StatusCode::CONFLICT,
            "Учётная запись изменилась. Войдите снова.".into(),
        ));
    }
    if reset {
        let token = headers
            .get("Authorization")
            .and_then(|h| h.to_str().ok())
            .and_then(|h| h.strip_prefix("Bearer "))
            .ok_or_else(unauthorized)?;
        session::Entity::delete_many()
            .filter(session::Column::UserId.eq(&identity.id))
            .filter(session::Column::TokenHash.ne(crate::digest(token.as_bytes())))
            .exec(&tx)
            .await?;
    }
    let current = account::Entity::find_by_id(&identity.id)
        .one(&tx)
        .await?
        .ok_or_else(unauthorized)?;
    tx.commit().await?;
    Ok(Json(Identity::user(current)))
}
pub(crate) async fn delete_user(
    State(state): State<AppState>,
    Extension(identity): Extension<Identity>,
    Path(id): Path<String>,
) -> Result<Json<Value>> {
    identity.admin()?;
    if id == INTERNAL {
        return Err(forbidden());
    }
    let tx = state.db.begin().await?;
    session::Entity::delete_many()
        .filter(session::Column::UserId.eq(&id))
        .exec(&tx)
        .await?;
    if account::Entity::delete_by_id(id)
        .exec(&tx)
        .await?
        .rows_affected
        == 0
    {
        return Err(missing());
    }
    tx.commit().await?;
    Ok(Json(json!({"ok":true})))
}
#[derive(Deserialize)]
pub(crate) struct ChangePassword {
    current_password: String,
    new_password: String,
}
pub(crate) async fn change_server_password(
    State(state): State<AppState>,
    Extension(identity): Extension<Identity>,
    Json(body): Json<ChangePassword>,
) -> Result<Json<Value>> {
    if !identity.internal {
        return Err(forbidden());
    }
    validate_password(&body.current_password)?;
    validate_password(&body.new_password)?;
    let previous = config(&state).await?;
    if !root_password(&state, &body.current_password).await? {
        return Err(bad("Неверный текущий пароль сервера."));
    }
    if body.current_password == body.new_password {
        return Err(bad("Новый пароль должен отличаться от текущего."));
    }
    let password_hash = hash(body.new_password).await?;
    let tx = state.db.begin().await?;
    let model = server_auth::ActiveModel {
        id: Set(INTERNAL.into()),
        password_hash: Set(password_hash),
        version: Set(Uuid::new_v4().to_string()),
    };
    if let Some(previous) = previous {
        let changed = server_auth::Entity::update_many()
            .set(model)
            .filter(server_auth::Column::Id.eq(INTERNAL))
            .filter(server_auth::Column::Version.eq(previous.version))
            .exec(&tx)
            .await?;
        if changed.rows_affected != 1 {
            return Err(ApiError(
                StatusCode::CONFLICT,
                "Пароль уже изменён. Войдите снова.".into(),
            ));
        }
    } else {
        model.insert(&tx).await?;
    }
    session::Entity::delete_many()
        .filter(session::Column::UserId.eq(INTERNAL))
        .exec(&tx)
        .await?;
    tx.commit().await?;
    Ok(Json(json!({"ok":true})))
}
