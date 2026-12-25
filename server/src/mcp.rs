//! Model Context Protocol (MCP) JSON-RPC 2.0 Streamable HTTP server and shared AI tool engine.
//!
//! Provides:
//! - `POST /mcp` — standard MCP endpoint (`initialize`, `notifications/initialized`, `ping`,
//!   `tools/list`, `tools/call`, `resources/list`, `resources/read`) with full map CRUD,
//!   search, analytics, geocoding, attachment inspection, and map focusing.
//! - OpenAI-compatible tool definitions & runtime dispatcher used by `/ai/chat` so the built-in
//!   assistant shares the exact same MCP capabilities (read/analyze/show live, write via
//!   user-confirmed `/ai/actions/apply`).
use crate::{
    AppState, Point,
    entities::{file, point},
    error::{ApiError, Result, bad, missing},
    geocoder::{Geocoder, MapRegion, extract_place_queries},
    models::validate_name,
};
use axum::{
    Extension, Json,
    extract::State,
    http::StatusCode,
    response::{IntoResponse, Response},
};
use regex::Regex;
use sea_orm::{
    ActiveModelTrait, DatabaseConnection, EntityTrait, IsolationLevel, QueryOrder, Set,
    TransactionTrait,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    sync::{Arc, LazyLock},
};

const PROTOCOL_VERSION: &str = "2025-03-26";
const MAX_ACTIONS: usize = 100;
const MAX_ATTACHMENT_PREVIEW_CHARS: usize = 6000;

static FIRST_NUMBER: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\d+(?:[.,]\d+)?").unwrap());

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub(crate) enum ChatAction {
    Create {
        point: Point,
        summary: String,
    },
    Update {
        point_id: String,
        #[serde(default)]
        point_name: Option<String>,
        patch: PointPatch,
        summary: String,
    },
    Recolor {
        point_ids: Vec<String>,
        color: String,
        summary: String,
    },
    Delete {
        point_id: String,
        #[serde(default)]
        point_name: Option<String>,
        summary: String,
    },
}

#[derive(Clone, Debug, Default, Deserialize, Serialize)]
pub(crate) struct PointPatch {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lat: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lng: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<Option<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub deep: Option<Option<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub filters: Option<Option<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub debit: Option<Option<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub comments: Option<Option<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub color: Option<String>,
}

#[derive(Default)]
pub(crate) struct ChatToolSession {
    pub focus_ids: Vec<String>,
    pub actions: Vec<ChatAction>,
    pub points: Vec<Point>,
    pub tools_used: Vec<String>,
    pub notes: Vec<String>,
}

impl ChatToolSession {
    fn record_tool(&mut self, name: &str) {
        if !self.tools_used.iter().any(|existing| existing == name) {
            self.tools_used.push(name.to_string());
        }
    }

    fn record_focus(&mut self, ids: &[String]) {
        for id in ids {
            if !self.focus_ids.iter().any(|existing| existing == id) {
                self.focus_ids.push(id.clone());
            }
        }
    }
}

#[derive(Deserialize)]
pub(crate) struct ApplyActionsInput {
    pub actions: Vec<ChatAction>,
}

#[derive(Serialize)]
pub(crate) struct ApplyActionsResult {
    pub created: Vec<Point>,
    pub updated: Vec<Point>,
    pub recolored: Vec<String>,
    pub deleted: Vec<String>,
    pub focus_ids: Vec<String>,
    pub summary: String,
}

#[derive(Deserialize)]
pub(crate) struct RpcRequest {
    jsonrpc: String,
    #[serde(default)]
    id: Option<Value>,
    method: String,
    #[serde(default)]
    params: Value,
}

fn rpc_ok(id: Value, result: Value) -> Response {
    Json(json!({
        "jsonrpc": "2.0",
        "id": id,
        "result": result,
    }))
    .into_response()
}

fn rpc_err(id: Value, code: i32, message: impl Into<String>) -> Response {
    Json(json!({
        "jsonrpc": "2.0",
        "id": id,
        "error": {
            "code": code,
            "message": message.into(),
        }
    }))
    .into_response()
}

/// Standard MCP Streamable HTTP endpoint (`POST /mcp`).
pub(crate) async fn handle_rpc(
    State(state): State<AppState>,
    Extension(ai): Extension<Arc<crate::assistant::Assistant>>,
    Json(req): Json<RpcRequest>,
) -> Response {
    if req.jsonrpc != "2.0" {
        return rpc_err(
            req.id.unwrap_or(Value::Null),
            -32600,
            "Invalid Request: jsonrpc must be \"2.0\"",
        );
    }
    // Notifications have no `id` and expect 202 Accepted with no body.
    if req.id.is_none() || req.method.starts_with("notifications/") {
        return StatusCode::ACCEPTED.into_response();
    }
    let id = req.id.unwrap_or(Value::Null);
    match req.method.as_str() {
        "initialize" => rpc_ok(
            id,
            json!({
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {
                    "tools": { "listChanged": false },
                    "resources": { "subscribe": false, "listChanged": false }
                },
                "serverInfo": {
                    "name": "intaract-map-server",
                    "version": env!("CARGO_PKG_VERSION")
                },
                "instructions": "MCP-сервер интерактивной карты скважин. Доступны просмотр, поиск, аналитика по всей базе, чтение вложений (.car), геокодирование населённых пунктов, показ точек на карте, а также добавление, редактирование, перекрашивание и удаление точек."
            }),
        ),
        "ping" => rpc_ok(id, json!({})),
        "tools/list" => rpc_ok(id, json!({ "tools": mcp_tool_catalog() })),
        "tools/call" => {
            let Some(name) = req.params.get("name").and_then(Value::as_str) else {
                return rpc_err(id, -32602, "Missing tool name");
            };
            let args = req
                .params
                .get("arguments")
                .cloned()
                .unwrap_or_else(|| json!({}));
            match run_mcp_tool(&state.db, ai.geocoder(), name, &args).await {
                Ok(data) => {
                    let text =
                        serde_json::to_string_pretty(&data).unwrap_or_else(|_| data.to_string());
                    rpc_ok(
                        id,
                        json!({
                            "content": [{ "type": "text", "text": text }],
                            "structuredContent": data,
                            "isError": false
                        }),
                    )
                }
                Err(ApiError(_, message)) => rpc_ok(
                    id,
                    json!({
                        "content": [{ "type": "text", "text": message }],
                        "isError": true
                    }),
                ),
            }
        }
        "resources/list" => rpc_ok(
            id,
            json!({
                "resources": [
                    {
                        "uri": "map://points",
                        "name": "Все точки карты",
                        "description": "Полный список точек скважин с координатами, параметрами и именами вложений.",
                        "mimeType": "application/json"
                    },
                    {
                        "uri": "map://stats",
                        "name": "Аналитика карты",
                        "description": "Точная статистика по всей базе: количество точек, глубины, дебиты, цвета, пропуски, дубликаты и границы области.",
                        "mimeType": "application/json"
                    }
                ]
            }),
        ),
        "resources/read" => {
            let Some(uri) = req.params.get("uri").and_then(Value::as_str) else {
                return rpc_err(id, -32602, "Missing resource uri");
            };
            match read_resource(&state.db, uri).await {
                Ok(data) => {
                    let text =
                        serde_json::to_string_pretty(&data).unwrap_or_else(|_| data.to_string());
                    rpc_ok(
                        id,
                        json!({
                            "contents": [{
                                "uri": uri,
                                "mimeType": "application/json",
                                "text": text
                            }]
                        }),
                    )
                }
                Err(ApiError(status, message)) => {
                    let code = if status == StatusCode::NOT_FOUND {
                        -32002
                    } else {
                        -32602
                    };
                    rpc_err(id, code, message)
                }
            }
        }
        _ => rpc_err(id, -32601, format!("Method not found: {}", req.method)),
    }
}

/// Apply user-confirmed AI actions transactionally (`POST /ai/actions/apply`).
pub(crate) async fn apply_actions_route(
    State(state): State<AppState>,
    Json(input): Json<ApplyActionsInput>,
) -> Result<Json<ApplyActionsResult>> {
    let result = apply_chat_actions(&state.db, input.actions).await?;
    Ok(Json(result))
}

pub(crate) async fn apply_chat_actions(
    db: &DatabaseConnection,
    actions: Vec<ChatAction>,
) -> Result<ApplyActionsResult> {
    if actions.is_empty() {
        return Err(bad("Список действий пуст."));
    }
    if actions.len() > MAX_ACTIONS {
        return Err(bad("За один раз можно применить не более 100 действий."));
    }

    let tx = db
        .begin_with_config(Some(IsolationLevel::Serializable), None)
        .await?;

    let mut created = Vec::new();
    let mut updated = Vec::new();
    let mut recolored = Vec::new();
    let mut deleted = Vec::new();
    let mut focus_ids = Vec::new();
    let mut deleted_files_candidates = Vec::new();

    for action in actions {
        match action {
            ChatAction::Create { mut point, .. } => {
                if point.id.trim().is_empty() {
                    point.id = uuid::Uuid::new_v4().to_string();
                }
                point.file_name.clear();
                point.file_names.clear();
                point.normalize()?;
                if point::Entity::find_by_id(&point.id)
                    .one(&tx)
                    .await?
                    .is_some()
                {
                    point.id = uuid::Uuid::new_v4().to_string();
                }
                point.active().insert(&tx).await?;
                focus_ids.push(point.id.clone());
                created.push(point);
            }
            ChatAction::Update {
                point_id, patch, ..
            } => {
                let model = point::Entity::find_by_id(&point_id)
                    .one(&tx)
                    .await?
                    .ok_or_else(|| bad(&format!("Точка {point_id} не найдена.")))?;
                let mut pt = Point::from(model);
                apply_patch(&mut pt, &patch)?;
                pt.active().update(&tx).await?;
                focus_ids.push(pt.id.clone());
                updated.push(pt);
            }
            ChatAction::Recolor {
                point_ids, color, ..
            } => {
                let normalized_color = normalize_color_strict(&color)?;
                if point_ids.is_empty() {
                    return Err(bad("Для перекрашивания не указаны точки."));
                }
                for point_id in point_ids {
                    let model = point::Entity::find_by_id(&point_id)
                        .one(&tx)
                        .await?
                        .ok_or_else(|| bad(&format!("Точка {point_id} не найдена.")))?;
                    point::ActiveModel {
                        id: Set(model.id.clone()),
                        color: Set(normalized_color.clone()),
                        ..Default::default()
                    }
                    .update(&tx)
                    .await?;
                    focus_ids.push(model.id.clone());
                    if !recolored.contains(&model.id) {
                        recolored.push(model.id);
                    }
                }
            }
            ChatAction::Delete { point_id, .. } => {
                let model = point::Entity::find_by_id(&point_id)
                    .one(&tx)
                    .await?
                    .ok_or_else(|| bad(&format!("Точка {point_id} не найдена.")))?;
                let pt = Point::from(model);
                point::Entity::delete_by_id(&point_id).exec(&tx).await?;
                deleted_files_candidates.extend(pt.file_names);
                deleted.push(point_id);
            }
        }
    }

    if !deleted_files_candidates.is_empty() {
        let referenced: HashSet<String> = point::Entity::find()
            .all(&tx)
            .await?
            .into_iter()
            .flat_map(|p| Point::from(p).file_names)
            .collect();
        for name in deleted_files_candidates {
            if !referenced.contains(&name) {
                file::Entity::delete_by_id(name).exec(&tx).await?;
            }
        }
    }

    tx.commit().await?;

    // Deduplicate focus_ids preserving order and excluding deleted points.
    let deleted_set: HashSet<&str> = deleted.iter().map(String::as_str).collect();
    let mut unique_focus = Vec::new();
    let mut seen_focus = HashSet::new();
    for id in focus_ids {
        if !deleted_set.contains(id.as_str()) && seen_focus.insert(id.clone()) {
            unique_focus.push(id);
        }
    }

    let mut parts = Vec::new();
    if !created.is_empty() {
        parts.push(format!("создано: {}", created.len()));
    }
    if !updated.is_empty() {
        parts.push(format!("обновлено: {}", updated.len()));
    }
    if !recolored.is_empty() {
        parts.push(format!("перекрашено: {}", recolored.len()));
    }
    if !deleted.is_empty() {
        parts.push(format!("удалено: {}", deleted.len()));
    }
    let summary = if parts.is_empty() {
        "Изменений нет.".into()
    } else {
        format!("Применено — {}.", parts.join(", "))
    };

    Ok(ApplyActionsResult {
        created,
        updated,
        recolored,
        deleted,
        focus_ids: unique_focus,
        summary,
    })
}

/// MCP `tools/list` catalog (direct MCP clients have full read + write access).
fn mcp_tool_catalog() -> Vec<Value> {
    let mut tools = read_tool_specs();
    tools.extend(mcp_write_tool_specs());
    tools
}

/// OpenAI-compatible `tools` definitions for built-in `/ai/chat`.
pub(crate) fn chat_tool_definitions(mode: &str) -> Vec<Value> {
    let mut specs = read_tool_specs();
    if mode == "create" {
        specs.extend(chat_propose_tool_specs());
    }
    specs
        .into_iter()
        .map(|spec| {
            json!({
                "type": "function",
                "function": {
                    "name": spec["name"],
                    "description": spec["description"],
                    "parameters": spec["inputSchema"]
                }
            })
        })
        .collect()
}

fn read_tool_specs() -> Vec<Value> {
    vec![
        json!({
            "name": "list_points",
            "description": "Получить список точек карты с фильтрацией по цвету, наличию вложений, диапазону глубины (м) и географической области (bbox).",
            "annotations": { "readOnlyHint": true, "idempotentHint": true },
            "inputSchema": {
                "type": "object",
                "properties": {
                    "color": { "type": "string", "description": "Фильтр по HEX-цвету, например #4361ee" },
                    "has_attachments": { "type": "boolean", "description": "true — только с вложениями, false — без вложений" },
                    "min_depth": { "type": "number", "description": "Минимальная глубина (м)" },
                    "max_depth": { "type": "number", "description": "Максимальная глубина (м)" },
                    "min_lat": { "type": "number", "description": "Южная граница широты" },
                    "max_lat": { "type": "number", "description": "Северная граница широты" },
                    "min_lng": { "type": "number", "description": "Западная граница долготы" },
                    "max_lng": { "type": "number", "description": "Восточная граница долготы" },
                    "limit": { "type": "integer", "description": "Максимум точек (1..200, по умолчанию 50)" },
                    "offset": { "type": "integer", "description": "Смещение для постраничного просмотра" }
                }
            }
        }),
        json!({
            "name": "get_point",
            "description": "Получить полную карточку одной точки по её ID (координаты, глубина, фильтры, дебит, комментарии, цвет, список вложений).",
            "annotations": { "readOnlyHint": true, "idempotentHint": true },
            "inputSchema": {
                "type": "object",
                "properties": {
                    "point_id": { "type": "string", "description": "ID точки" }
                },
                "required": ["point_id"]
            }
        }),
        json!({
            "name": "search_points",
            "description": "Поиск точек по тексту (название, комментарии, фильтры, дебит, глубина, вложения, ID) и/или поиск ближайших точек в радиусе от заданных координат.",
            "annotations": { "readOnlyHint": true, "idempotentHint": true },
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": { "type": "string", "description": "Текст для поиска (регистронезависимо)" },
                    "near_lat": { "type": "number", "description": "Широта центра поиска (WGS84)" },
                    "near_lng": { "type": "number", "description": "Долгота центра поиска (WGS84)" },
                    "radius_km": { "type": "number", "description": "Радиус поиска в километрах (если заданы near_lat и near_lng)" },
                    "limit": { "type": "integer", "description": "Максимум результатов (1..100, по умолчанию 30)" }
                }
            }
        }),
        json!({
            "name": "analyze_points",
            "description": "Выполнить точный статистический анализ ВСЕЙ базы точек: общее число, статистика глубин и дебитов (min/max/avg/median), самые глубокие и мелкие скважины, распределение по цветам, пропуски полей, потенциальные дубликаты, границы карты.",
            "annotations": { "readOnlyHint": true, "idempotentHint": true },
            "inputSchema": {
                "type": "object",
                "properties": {}
            }
        }),
        json!({
            "name": "geocode_place",
            "description": "Определить приблизительные координаты WGS84 (широта и долгота) по названию населённого пункта или СНТ через OpenStreetMap Nominatim строго в пределах Санкт-Петербурга и Ленинградской области (ЛО).",
            "annotations": { "readOnlyHint": true, "idempotentHint": true },
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": { "type": "string", "description": "Название посёлка, деревни, города или адреса" }
                },
                "required": ["query"]
            }
        }),
        json!({
            "name": "read_attachment",
            "description": "Прочитать содержимое вложенного файла точки (для .car возвращает разобранные метаданные и диапазон глубин замера; для текстовых файлов — фрагмент текста).",
            "annotations": { "readOnlyHint": true, "idempotentHint": true },
            "inputSchema": {
                "type": "object",
                "properties": {
                    "file_name": { "type": "string", "description": "Имя вложенного файла" },
                    "point_id": { "type": "string", "description": "Опционально: ID точки (если file_name не указан, читает первое вложение точки)" }
                }
            }
        }),
        json!({
            "name": "show_points",
            "description": "Показать и подсветить выбранные точки на карте пользователя, приблизив камеру к ним. Всегда вызывай этот инструмент, когда пользователь просит «покажи на карте», «найди и покажи», «выдели точки».",
            "annotations": { "readOnlyHint": true, "idempotentHint": true },
            "inputSchema": {
                "type": "object",
                "properties": {
                    "point_ids": {
                        "type": "array",
                        "items": { "type": "string" },
                        "description": "Список ID точек, которые нужно показать и выделить на карте (до 100 шт.)"
                    }
                },
                "required": ["point_ids"]
            }
        }),
    ]
}

fn mcp_write_tool_specs() -> Vec<Value> {
    vec![
        json!({
            "name": "create_point",
            "description": "Создать новую точку скважины на карте. Если lat/lng не указаны, но задано name с населённым пунктом, сервер найдёт координаты строго в пределах Санкт-Петербурга и Ленинградской области (ЛО).",
            "annotations": { "readOnlyHint": false, "destructiveHint": false },
            "inputSchema": {
                "type": "object",
                "properties": {
                    "lat": { "type": "number", "description": "Широта WGS84 (-90..90)" },
                    "lng": { "type": "number", "description": "Долгота WGS84 (-180..180)" },
                    "name": { "type": "string", "description": "Только название посёлка/населённого пункта без лишнего (например «Лужки», «Вишневка»)" },
                    "deep": { "type": "string", "description": "Глубина скважины" },
                    "filters": { "type": "string", "description": "Интервалы фильтров" },
                    "debit": { "type": "string", "description": "Дебит скважины" },
                    "comments": { "type": "string", "description": "Оставляй пустым, если пользователь явно не указал комментарий" },
                    "color": { "type": "string", "description": "HEX-цвет маркера, например #4361ee" }
                }
            }
        }),
        json!({
            "name": "update_point",
            "description": "Изменить поля существующей точки (координаты, название, глубину, фильтры, дебит, комментарии, цвет). Обновляются только переданные поля.",
            "annotations": { "readOnlyHint": false, "destructiveHint": false },
            "inputSchema": {
                "type": "object",
                "properties": {
                    "point_id": { "type": "string", "description": "ID редактируемой точки" },
                    "lat": { "type": "number" },
                    "lng": { "type": "number" },
                    "name": { "type": ["string", "null"] },
                    "deep": { "type": ["string", "null"] },
                    "filters": { "type": ["string", "null"] },
                    "debit": { "type": ["string", "null"] },
                    "comments": { "type": ["string", "null"] },
                    "color": { "type": "string" }
                },
                "required": ["point_id"]
            }
        }),
        json!({
            "name": "recolor_points",
            "description": "Перекрасить одну или несколько точек на карте в заданный HEX-цвет.",
            "annotations": { "readOnlyHint": false, "destructiveHint": false },
            "inputSchema": {
                "type": "object",
                "properties": {
                    "point_ids": {
                        "type": "array",
                        "items": { "type": "string" },
                        "description": "Список ID точек"
                    },
                    "color": { "type": "string", "description": "Новый HEX-цвет, например #ef4444" }
                },
                "required": ["point_ids", "color"]
            }
        }),
        json!({
            "name": "delete_point",
            "description": "Удалить точку с карты по её ID (и неиспользуемые вложения, если они больше нигде не прикреплены).",
            "annotations": { "readOnlyHint": false, "destructiveHint": true },
            "inputSchema": {
                "type": "object",
                "properties": {
                    "point_id": { "type": "string", "description": "ID удаляемой точки" }
                },
                "required": ["point_id"]
            }
        }),
    ]
}

fn chat_propose_tool_specs() -> Vec<Value> {
    vec![
        json!({
            "name": "propose_create_point",
            "description": "Предложить пользователю добавить новую точку на карту (точка сохранится только после нажатия кнопки подтверждения). Если координаты не указаны, но задано название посёлка, сервер попробует найти координаты по названию.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "lat": { "type": "number", "description": "Широта WGS84 (опционально, если указан посёлок)" },
                    "lng": { "type": "number", "description": "Долгота WGS84 (опционально, если указан посёлок)" },
                    "name": { "type": "string", "description": "Только название посёлка/населённого пункта без лишнего (например «Лужки», «Вишневка»)" },
                    "deep": { "type": "string", "description": "Глубина скважины" },
                    "filters": { "type": "string", "description": "Интервалы фильтров" },
                    "debit": { "type": "string", "description": "Дебит скважины" },
                    "comments": { "type": "string", "description": "Оставляй пустым, если пользователь явно не указал комментарий" },
                    "color": { "type": "string", "description": "HEX-цвет маркера (по умолчанию #4361ee)" }
                }
            }
        }),
        json!({
            "name": "propose_update_point",
            "description": "Предложить пользователю изменить поля существующей точки (сохранится после подтверждения). Передавай только изменяемые поля.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "point_id": { "type": "string", "description": "ID существующей точки" },
                    "lat": { "type": "number" },
                    "lng": { "type": "number" },
                    "name": { "type": ["string", "null"] },
                    "deep": { "type": ["string", "null"] },
                    "filters": { "type": ["string", "null"] },
                    "debit": { "type": ["string", "null"] },
                    "comments": { "type": ["string", "null"] },
                    "color": { "type": "string" }
                },
                "required": ["point_id"]
            }
        }),
        json!({
            "name": "propose_recolor_points",
            "description": "Предложить пользователю перекрасить группу точек в заданный HEX-цвет (применится после подтверждения).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "point_ids": {
                        "type": "array",
                        "items": { "type": "string" },
                        "description": "Список ID точек"
                    },
                    "color": { "type": "string", "description": "HEX-цвет, например #e63946 или #2a9d8f" }
                },
                "required": ["point_ids", "color"]
            }
        }),
        json!({
            "name": "propose_delete_point",
            "description": "Предложить пользователю удалить точку с карты (удалится только после подтверждения).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "point_id": { "type": "string", "description": "ID удаляемой точки" }
                },
                "required": ["point_id"]
            }
        }),
    ]
}

/// Dispatch a tool call from `/ai/chat`: read/show tools run immediately, write tools stage proposals.
pub(crate) async fn run_chat_tool(
    db: &DatabaseConnection,
    geocoder: &Geocoder,
    mode: &str,
    user_prompt: &str,
    name: &str,
    args: &Value,
    session: &mut ChatToolSession,
) -> Value {
    session.record_tool(name);
    let outcome: Result<Value> = match name {
        "list_points" => tool_list_points(db, args).await,
        "get_point" => tool_get_point(db, args).await,
        "search_points" => tool_search_points(db, args).await,
        "analyze_points" => tool_analyze_points(db).await,
        "geocode_place" => tool_geocode_place(db, geocoder, args).await,
        "read_attachment" => tool_read_attachment(db, args).await,
        "show_points" => match tool_show_points(db, args).await {
            Ok(val) => {
                if let Some(ids) = val["focus_ids"].as_array() {
                    let parsed: Vec<String> = ids
                        .iter()
                        .filter_map(Value::as_str)
                        .map(str::to_string)
                        .collect();
                    session.record_focus(&parsed);
                }
                Ok(val)
            }
            Err(err) => Err(err),
        },
        "propose_create_point" => {
            if mode != "create" {
                Err(bad(
                    "В режиме «Анализ» добавление точек отключено. Переключите режим на «Добавить точки».",
                ))
            } else {
                stage_create_point(db, geocoder, user_prompt, args, session).await
            }
        }
        "propose_update_point" => {
            if mode != "create" {
                Err(bad(
                    "В режиме «Анализ» редактирование точек отключено. Переключите режим на «Добавить точки».",
                ))
            } else {
                stage_update_point(db, args, session).await
            }
        }
        "propose_recolor_points" => {
            if mode != "create" {
                Err(bad(
                    "В режиме «Анализ» перекрашивание точек отключено. Переключите режим на «Добавить точки».",
                ))
            } else {
                stage_recolor_points(db, args, session).await
            }
        }
        "propose_delete_point" => {
            if mode != "create" {
                Err(bad(
                    "В режиме «Анализ» удаление точек отключено. Переключите режим на «Добавить точки».",
                ))
            } else {
                stage_delete_point(db, args, session).await
            }
        }
        _ => Err(bad(&format!("Неизвестный инструмент: {name}"))),
    };

    match outcome {
        Ok(val) => val,
        Err(ApiError(_, message)) => json!({ "error": message }),
    }
}

/// Dispatch a direct MCP `tools/call` (full read + write).
async fn run_mcp_tool(
    db: &DatabaseConnection,
    geocoder: &Geocoder,
    name: &str,
    args: &Value,
) -> Result<Value> {
    match name {
        "list_points" => tool_list_points(db, args).await,
        "get_point" => tool_get_point(db, args).await,
        "search_points" => tool_search_points(db, args).await,
        "analyze_points" => tool_analyze_points(db).await,
        "geocode_place" => tool_geocode_place(db, geocoder, args).await,
        "read_attachment" => tool_read_attachment(db, args).await,
        "show_points" => tool_show_points(db, args).await,
        "create_point" => tool_create_point_direct(db, geocoder, args).await,
        "update_point" => tool_update_point_direct(db, args).await,
        "recolor_points" => tool_recolor_points_direct(db, args).await,
        "delete_point" => tool_delete_point_direct(db, args).await,
        _ => Err(bad(&format!("Unknown MCP tool: {name}"))),
    }
}

async fn read_resource(db: &DatabaseConnection, uri: &str) -> Result<Value> {
    if uri == "map://points" {
        let points = load_all_points(db).await?;
        return Ok(json!({ "total": points.len(), "points": points }));
    }
    if uri == "map://stats" {
        return tool_analyze_points(db).await;
    }
    if let Some(id) = uri.strip_prefix("map://points/") {
        return tool_get_point(db, &json!({ "point_id": id })).await;
    }
    Err(missing())
}

async fn load_all_points(db: &DatabaseConnection) -> Result<Vec<Point>> {
    Ok(point::Entity::find()
        .order_by_asc(point::Column::Id)
        .all(db)
        .await?
        .into_iter()
        .map(Point::from)
        .collect())
}

fn compact_point(p: &Point) -> Value {
    json!({
        "id": p.id,
        "name": p.name,
        "lat": p.lat,
        "lng": p.lng,
        "deep": p.deep,
        "filters": p.filters,
        "debit": p.debit,
        "comments": p.comments,
        "color": p.color,
        "fileNames": p.file_names,
    })
}

async fn tool_list_points(db: &DatabaseConnection, args: &Value) -> Result<Value> {
    let color = args
        .get("color")
        .and_then(Value::as_str)
        .map(|s| s.trim().to_lowercase())
        .filter(|s| !s.is_empty());
    let has_attachments = args.get("has_attachments").and_then(Value::as_bool);
    let min_depth = args.get("min_depth").and_then(Value::as_f64);
    let max_depth = args.get("max_depth").and_then(Value::as_f64);
    let min_lat = args.get("min_lat").and_then(Value::as_f64);
    let max_lat = args.get("max_lat").and_then(Value::as_f64);
    let min_lng = args.get("min_lng").and_then(Value::as_f64);
    let max_lng = args.get("max_lng").and_then(Value::as_f64);
    let limit = args
        .get("limit")
        .and_then(Value::as_u64)
        .unwrap_or(50)
        .clamp(1, 200) as usize;
    let offset = args.get("offset").and_then(Value::as_u64).unwrap_or(0) as usize;

    let all = load_all_points(db).await?;
    let total_in_db = all.len();
    let filtered: Vec<Point> = all
        .into_iter()
        .filter(|p| {
            if let Some(c) = color.as_deref()
                && p.color.to_lowercase() != c
            {
                return false;
            }
            if let Some(want_att) = has_attachments
                && p.file_names.is_empty() == want_att
            {
                return false;
            }
            if min_depth.is_some() || max_depth.is_some() {
                let Some(d) = p.deep.as_deref().and_then(extract_depth_m) else {
                    return false;
                };
                if min_depth.is_some_and(|min| d < min) || max_depth.is_some_and(|max| d > max) {
                    return false;
                }
            }
            if min_lat.is_some_and(|v| p.lat < v)
                || max_lat.is_some_and(|v| p.lat > v)
                || min_lng.is_some_and(|v| p.lng < v)
                || max_lng.is_some_and(|v| p.lng > v)
            {
                return false;
            }
            true
        })
        .collect();

    let matched = filtered.len();
    let page: Vec<Value> = filtered
        .into_iter()
        .skip(offset)
        .take(limit)
        .map(|p| compact_point(&p))
        .collect();

    Ok(json!({
        "total_in_db": total_in_db,
        "matched": matched,
        "offset": offset,
        "returned": page.len(),
        "points": page
    }))
}

async fn tool_get_point(db: &DatabaseConnection, args: &Value) -> Result<Value> {
    let id = args
        .get("point_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| bad("Укажите point_id."))?;
    let model = point::Entity::find_by_id(id)
        .one(db)
        .await?
        .ok_or_else(|| bad(&format!("Точка с id «{id}» не найдена.")))?;
    let p = Point::from(model);
    Ok(json!({ "point": compact_point(&p) }))
}

async fn tool_search_points(db: &DatabaseConnection, args: &Value) -> Result<Value> {
    let query = args
        .get("query")
        .and_then(Value::as_str)
        .map(|s| s.trim().to_lowercase())
        .filter(|s| !s.is_empty());
    let near_lat = args.get("near_lat").and_then(Value::as_f64);
    let near_lng = args.get("near_lng").and_then(Value::as_f64);
    let radius_km = args.get("radius_km").and_then(Value::as_f64);
    let limit = args
        .get("limit")
        .and_then(Value::as_u64)
        .unwrap_or(30)
        .clamp(1, 100) as usize;

    if query.is_none() && (near_lat.is_none() || near_lng.is_none()) {
        return Err(bad(
            "Укажите текст query или координаты near_lat и near_lng.",
        ));
    }

    let tokens: Vec<String> = query
        .as_deref()
        .map(|q| {
            q.split_whitespace()
                .filter(|t| !t.is_empty())
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default();

    let all = load_all_points(db).await?;
    let mut hits: Vec<(Option<f64>, i32, Point)> = Vec::new();
    for p in all {
        let mut score = 0i32;
        if !tokens.is_empty() {
            let name_l = p.name.as_deref().unwrap_or("").to_lowercase();
            let hay = format!(
                "{} {} {} {} {} {} {}",
                p.id.to_lowercase(),
                name_l,
                p.deep.as_deref().unwrap_or("").to_lowercase(),
                p.filters.as_deref().unwrap_or("").to_lowercase(),
                p.debit.as_deref().unwrap_or("").to_lowercase(),
                p.comments.as_deref().unwrap_or("").to_lowercase(),
                p.file_names.join(" ").to_lowercase()
            );
            if !tokens.iter().all(|t| hay.contains(t.as_str())) {
                continue;
            }
            if let Some(q) = query.as_deref() {
                if name_l == q {
                    score += 100;
                } else if name_l.contains(q) {
                    score += 50;
                } else {
                    score += 10;
                }
            }
        }
        let dist = match (near_lat, near_lng) {
            (Some(lat), Some(lng)) => {
                if !(-90.0..=90.0).contains(&lat) || !(-180.0..=180.0).contains(&lng) {
                    return Err(bad("Некорректные координаты near_lat/near_lng."));
                }
                let d = haversine_km(lat, lng, p.lat, p.lng);
                if let Some(r) = radius_km
                    && d > r
                {
                    continue;
                }
                Some(d)
            }
            _ => None,
        };
        hits.push((dist, score, p));
    }

    if near_lat.is_some() && near_lng.is_some() {
        hits.sort_by(|a, b| {
            a.0.unwrap_or(f64::INFINITY)
                .partial_cmp(&b.0.unwrap_or(f64::INFINITY))
                .unwrap_or(std::cmp::Ordering::Equal)
        });
    } else {
        hits.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.2.id.cmp(&b.2.id)));
    }

    let total_matched = hits.len();
    let results: Vec<Value> = hits
        .into_iter()
        .take(limit)
        .map(|(dist, _, p)| {
            let mut item = compact_point(&p);
            if let Some(km) = dist {
                item["distance_km"] = json!((km * 1000.0).round() / 1000.0);
            }
            item
        })
        .collect();

    Ok(json!({
        "total_matched": total_matched,
        "returned": results.len(),
        "points": results
    }))
}

async fn tool_analyze_points(db: &DatabaseConnection) -> Result<Value> {
    let all = load_all_points(db).await?;
    let total = all.len();
    let mut depths: Vec<(f64, &Point)> = Vec::new();
    let mut debits: Vec<f64> = Vec::new();
    let mut by_color: BTreeMap<String, usize> = BTreeMap::new();
    let mut missing_name = 0usize;
    let mut missing_depth = 0usize;
    let mut missing_filters = 0usize;
    let mut missing_debit = 0usize;
    let mut missing_comments = 0usize;
    let mut with_attachments = 0usize;
    let mut total_attachment_links = 0usize;
    let mut by_norm_name: HashMap<String, Vec<&Point>> = HashMap::new();

    let mut min_lat = f64::INFINITY;
    let mut max_lat = f64::NEG_INFINITY;
    let mut min_lng = f64::INFINITY;
    let mut max_lng = f64::NEG_INFINITY;
    let mut sum_lat = 0.0;
    let mut sum_lng = 0.0;

    for p in &all {
        *by_color.entry(p.color.to_lowercase()).or_default() += 1;
        if p.name.as_deref().is_none_or(|s| s.trim().is_empty()) {
            missing_name += 1;
        } else if let Some(name) = p.name.as_deref() {
            by_norm_name
                .entry(name.trim().to_lowercase())
                .or_default()
                .push(p);
        }
        if let Some(d) = p.deep.as_deref().and_then(extract_depth_m) {
            depths.push((d, p));
        } else {
            missing_depth += 1;
        }
        if p.filters.as_deref().is_none_or(|s| s.trim().is_empty()) {
            missing_filters += 1;
        }
        if let Some(q) = p.debit.as_deref().and_then(extract_first_number) {
            debits.push(q);
        } else if p.debit.as_deref().is_none_or(|s| s.trim().is_empty()) {
            missing_debit += 1;
        }
        if p.comments.as_deref().is_none_or(|s| s.trim().is_empty()) {
            missing_comments += 1;
        }
        if !p.file_names.is_empty() {
            with_attachments += 1;
            total_attachment_links += p.file_names.len();
        }
        min_lat = min_lat.min(p.lat);
        max_lat = max_lat.max(p.lat);
        min_lng = min_lng.min(p.lng);
        max_lng = max_lng.max(p.lng);
        sum_lat += p.lat;
        sum_lng += p.lng;
    }

    depths.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
    let depth_stats = if depths.is_empty() {
        json!(null)
    } else {
        let count = depths.len();
        let sum: f64 = depths.iter().map(|(v, _)| *v).sum();
        let median = if count % 2 == 1 {
            depths[count / 2].0
        } else {
            (depths[count / 2 - 1].0 + depths[count / 2].0) / 2.0
        };
        let shallowest: Vec<Value> = depths
            .iter()
            .take(5)
            .map(|(d, p)| json!({ "id": p.id, "name": p.name, "deep": p.deep, "depth_m": d }))
            .collect();
        let deepest: Vec<Value> = depths
            .iter()
            .rev()
            .take(5)
            .map(|(d, p)| json!({ "id": p.id, "name": p.name, "deep": p.deep, "depth_m": d }))
            .collect();
        json!({
            "parsed_count": count,
            "min_m": round2(depths.first().unwrap().0),
            "max_m": round2(depths.last().unwrap().0),
            "avg_m": round2(sum / count as f64),
            "median_m": round2(median),
            "deepest_top5": deepest,
            "shallowest_top5": shallowest
        })
    };

    debits.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let debit_stats = if debits.is_empty() {
        json!(null)
    } else {
        let count = debits.len();
        let sum: f64 = debits.iter().sum();
        json!({
            "parsed_count": count,
            "min": round2(*debits.first().unwrap()),
            "max": round2(*debits.last().unwrap()),
            "avg": round2(sum / count as f64),
        })
    };

    let mut duplicate_names: Vec<Value> = by_norm_name
        .into_iter()
        .filter(|(_, group)| group.len() > 1)
        .map(|(name, group)| {
            json!({
                "name": name,
                "count": group.len(),
                "point_ids": group.iter().map(|p| &p.id).collect::<Vec<_>>()
            })
        })
        .collect();
    duplicate_names.sort_by(|a, b| {
        b["count"]
            .as_u64()
            .cmp(&a["count"].as_u64())
            .then_with(|| a["name"].as_str().cmp(&b["name"].as_str()))
    });
    duplicate_names.truncate(20);

    // Nearby duplicate candidates (within 20 meters), bounded check up to 2000 points.
    let mut nearby_pairs = Vec::new();
    if all.len() <= 2000 {
        'outer: for i in 0..all.len() {
            for j in (i + 1)..all.len() {
                let d_m = haversine_km(all[i].lat, all[i].lng, all[j].lat, all[j].lng) * 1000.0;
                if d_m <= 20.0 {
                    nearby_pairs.push(json!({
                        "distance_m": round2(d_m),
                        "a": { "id": all[i].id, "name": all[i].name },
                        "b": { "id": all[j].id, "name": all[j].name }
                    }));
                    if nearby_pairs.len() >= 20 {
                        break 'outer;
                    }
                }
            }
        }
    }

    let bounds = if total > 0 {
        json!({
            "min_lat": min_lat,
            "max_lat": max_lat,
            "min_lng": min_lng,
            "max_lng": max_lng,
            "center_lat": sum_lat / total as f64,
            "center_lng": sum_lng / total as f64,
        })
    } else {
        json!(null)
    };

    Ok(json!({
        "total_points": total,
        "with_attachments": with_attachments,
        "without_attachments": total.saturating_sub(with_attachments),
        "total_attachment_links": total_attachment_links,
        "missing_fields": {
            "name": missing_name,
            "deep": missing_depth,
            "filters": missing_filters,
            "debit": missing_debit,
            "comments": missing_comments,
        },
        "colors": by_color,
        "depth_stats": depth_stats,
        "debit_stats": debit_stats,
        "bounds": bounds,
        "duplicate_names": duplicate_names,
        "nearby_duplicate_pairs_20m": nearby_pairs,
    }))
}

async fn tool_geocode_place(
    db: &DatabaseConnection,
    geocoder: &Geocoder,
    args: &Value,
) -> Result<Value> {
    let query = args
        .get("query")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| bad("Укажите название населённого пункта или адреса в query."))?;
    if !geocoder.is_enabled() {
        return Err(bad("Геокодирование отключено на сервере."));
    }
    let all = load_all_points(db).await?;
    let region = MapRegion::from_points(&all);
    let mut queries = vec![query.to_string()];
    for extra in extract_place_queries(Some(query), None, None) {
        if !queries.iter().any(|q| q.eq_ignore_ascii_case(&extra)) {
            queries.push(extra);
        }
    }
    let Some(outcome) = geocoder.lookup(&queries, Some(&region)).await else {
        return Ok(json!({
            "found": false,
            "query": query,
            "message": format!("Населённый пункт «{query}» не найден в Санкт-Петербурге и Ленинградской области. Уточните район ЛО или укажите координаты вручную.")
        }));
    };
    Ok(json!({
        "found": true,
        "query": outcome.query,
        "best": {
            "lat": outcome.best.lat,
            "lng": outcome.best.lng,
            "display_name": outcome.best.display_name,
        },
        "alternatives": outcome.alternatives.iter().map(|a| json!({
            "lat": a.lat,
            "lng": a.lng,
            "display_name": a.display_name,
        })).collect::<Vec<_>>(),
        "note": outcome.review_note(),
    }))
}

async fn tool_read_attachment(db: &DatabaseConnection, args: &Value) -> Result<Value> {
    let mut file_name = args
        .get("file_name")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);

    if file_name.is_none()
        && let Some(point_id) = args
            .get("point_id")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
    {
        let model = point::Entity::find_by_id(point_id)
            .one(db)
            .await?
            .ok_or_else(|| bad(&format!("Точка «{point_id}» не найдена.")))?;
        let p = Point::from(model);
        file_name = p.file_names.first().cloned();
        if file_name.is_none() {
            return Err(bad("У указанной точки нет прикреплённых файлов."));
        }
    }

    let file_name = file_name.ok_or_else(|| bad("Укажите file_name или point_id с вложениями."))?;
    validate_name(&file_name)?;

    let stored = file::Entity::find_by_id(&file_name)
        .one(db)
        .await?
        .ok_or_else(|| bad(&format!("Файл «{file_name}» не найден в базе.")))?;

    let ext = file_name.rsplit('.').next().unwrap_or("").to_lowercase();
    if ext == "car" {
        let parsed = crate::assistant_import::summarize_car_bytes(&stored.data);
        return Ok(json!({
            "file_name": stored.name,
            "size_bytes": stored.data.len(),
            "sha256": stored.sha256,
            "kind": "car",
            "car": parsed,
        }));
    }

    if matches!(ext.as_str(), "txt" | "csv" | "json" | "md" | "log" | "gddf") {
        let decoded = crate::assistant_import::decode_text_bytes(&stored.data);
        let truncated = decoded.chars().count() > MAX_ATTACHMENT_PREVIEW_CHARS;
        let excerpt: String = decoded.chars().take(MAX_ATTACHMENT_PREVIEW_CHARS).collect();
        return Ok(json!({
            "file_name": stored.name,
            "size_bytes": stored.data.len(),
            "sha256": stored.sha256,
            "kind": "text",
            "truncated": truncated,
            "content": excerpt,
        }));
    }

    Ok(json!({
        "file_name": stored.name,
        "size_bytes": stored.data.len(),
        "sha256": stored.sha256,
        "kind": "binary",
        "message": "Бинарный файл: текстовое чтение недоступно."
    }))
}

async fn tool_show_points(db: &DatabaseConnection, args: &Value) -> Result<Value> {
    let ids: Vec<String> = args
        .get("point_ids")
        .and_then(Value::as_array)
        .ok_or_else(|| bad("Укажите массив point_ids."))?
        .iter()
        .filter_map(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
        .collect();
    if ids.is_empty() {
        return Err(bad("Список point_ids пуст."));
    }
    if ids.len() > MAX_ACTIONS {
        return Err(bad("Нельзя показать более 100 точек за один вызов."));
    }

    let mut focus_ids = Vec::new();
    let mut matched = Vec::new();
    let mut missing_ids = Vec::new();
    let mut seen = HashSet::new();
    for id in ids {
        if !seen.insert(id.clone()) {
            continue;
        }
        if let Some(model) = point::Entity::find_by_id(&id).one(db).await? {
            let p = Point::from(model);
            focus_ids.push(p.id.clone());
            matched.push(json!({
                "id": p.id,
                "name": p.name,
                "lat": p.lat,
                "lng": p.lng,
                "deep": p.deep,
                "color": p.color
            }));
        } else {
            missing_ids.push(id);
        }
    }
    if focus_ids.is_empty() {
        return Err(bad("Ни одна из указанных точек не найдена в базе."));
    }

    Ok(json!({
        "focus_ids": focus_ids,
        "shown_count": matched.len(),
        "points": matched,
        "missing_ids": missing_ids
    }))
}

async fn build_point_from_args(
    db: &DatabaseConnection,
    geocoder: &Geocoder,
    args: &Value,
    user_prompt: Option<&str>,
) -> Result<(Point, Option<String>)> {
    let mut lat = args.get("lat").and_then(Value::as_f64);
    let mut lng = args.get("lng").and_then(Value::as_f64);
    let name = opt_string_arg(args.get("name"));
    let deep = opt_string_arg(args.get("deep"));
    let filters = opt_string_arg(args.get("filters"));
    let debit = opt_string_arg(args.get("debit"));
    let comments = opt_string_arg(args.get("comments"));
    let color = args
        .get("color")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(normalize_color_strict)
        .transpose()?
        .or_else(|| color_for_depth(deep.as_deref()).map(str::to_string))
        .unwrap_or_else(|| "#4361ee".into());

    let mut geocode_note = None;
    let existing = load_all_points(db).await?;
    let region = MapRegion::from_points(&existing);

    // If the LLM hallucinated coordinates outside SPb/LO when the user didn't provide them,
    // discard them and geocode strictly within SPb/LO instead.
    if let (Some(prompt), Some(lat_v), Some(lng_v)) = (user_prompt, lat, lng)
        && geocoder.is_enabled()
        && !region.contains(lat_v, lng_v)
        && !crate::geocoder::prompt_mentions_coords(prompt, lat_v, lng_v)
    {
        lat = None;
        lng = None;
    }

    if lat.is_none() || lng.is_none() {
        if !geocoder.is_enabled() {
            return Err(bad("Укажите числовые координаты lat и lng."));
        }
        let queries = extract_place_queries(name.as_deref(), comments.as_deref(), None);
        if queries.is_empty() {
            return Err(bad(
                "Укажите координаты lat/lng или название населённого пункта в name.",
            ));
        }
        let outcome = geocoder
            .lookup(&queries, Some(&region))
            .await
            .ok_or_else(|| {
                bad("Населённый пункт не найден в Санкт-Петербурге и Ленинградской области — уточните район ЛО или укажите координаты вручную.")
            })?;
        lat = Some(outcome.best.lat);
        lng = Some(outcome.best.lng);
        geocode_note = Some(outcome.review_note());
    }

    let name = crate::assistant::clean_settlement_name(name.as_deref());
    let comments = crate::assistant::sanitize_ai_comment(comments.as_deref());

    let mut pt = Point {
        id: uuid::Uuid::new_v4().to_string(),
        lat: lat.unwrap(),
        lng: lng.unwrap(),
        name,
        deep,
        filters,
        debit,
        comments,
        color,
        file_name: String::new(),
        file_names: vec![],
    };
    pt.normalize()?;
    Ok((pt, geocode_note))
}

fn parse_patch_from_args(args: &Value) -> Result<PointPatch> {
    let mut patch = PointPatch::default();
    let Some(obj) = args.as_object() else {
        return Err(bad("Аргументы должны быть JSON-объектом."));
    };
    if let Some(v) = obj.get("lat") {
        let lat = v
            .as_f64()
            .filter(|n| n.is_finite() && (-90.0..=90.0).contains(n))
            .ok_or_else(|| bad("Некорректная широта lat."))?;
        patch.lat = Some(lat);
    }
    if let Some(v) = obj.get("lng") {
        let lng = v
            .as_f64()
            .filter(|n| n.is_finite() && (-180.0..=180.0).contains(n))
            .ok_or_else(|| bad("Некорректная долгота lng."))?;
        patch.lng = Some(lng);
    }
    if let Some(v) = obj.get("name") {
        patch.name = Some(opt_string_arg(Some(v)));
    }
    if let Some(v) = obj.get("deep") {
        patch.deep = Some(opt_string_arg(Some(v)));
    }
    if let Some(v) = obj.get("filters") {
        patch.filters = Some(opt_string_arg(Some(v)));
    }
    if let Some(v) = obj.get("debit") {
        patch.debit = Some(opt_string_arg(Some(v)));
    }
    if let Some(v) = obj.get("comments") {
        patch.comments = Some(opt_string_arg(Some(v)));
    }
    if let Some(v) = obj.get("color") {
        let color = v
            .as_str()
            .ok_or_else(|| bad("Цвет color должен быть строкой #RRGGBB."))?;
        patch.color = Some(normalize_color_strict(color)?);
    }
    if patch.lat.is_none()
        && patch.lng.is_none()
        && patch.name.is_none()
        && patch.deep.is_none()
        && patch.filters.is_none()
        && patch.debit.is_none()
        && patch.comments.is_none()
        && patch.color.is_none()
    {
        return Err(bad("Укажите хотя бы одно поле для обновления."));
    }
    Ok(patch)
}

fn apply_patch(pt: &mut Point, patch: &PointPatch) -> Result<()> {
    if let Some(lat) = patch.lat {
        pt.lat = lat;
    }
    if let Some(lng) = patch.lng {
        pt.lng = lng;
    }
    if let Some(name) = &patch.name {
        pt.name = name.clone();
    }
    if let Some(deep) = &patch.deep {
        pt.deep = deep.clone();
    }
    if let Some(filters) = &patch.filters {
        pt.filters = filters.clone();
    }
    if let Some(debit) = &patch.debit {
        pt.debit = debit.clone();
    }
    if let Some(comments) = &patch.comments {
        pt.comments = comments.clone();
    }
    if let Some(color) = &patch.color {
        pt.color = normalize_color_strict(color)?;
    }
    pt.normalize()
}

fn describe_patch(name: &str, patch: &PointPatch) -> String {
    let mut fields = Vec::new();
    if let (Some(lat), Some(lng)) = (patch.lat, patch.lng) {
        fields.push(format!("координаты → {lat:.6}, {lng:.6}"));
    } else if let Some(lat) = patch.lat {
        fields.push(format!("широта → {lat:.6}"));
    } else if let Some(lng) = patch.lng {
        fields.push(format!("долгота → {lng:.6}"));
    }
    if let Some(v) = &patch.name {
        fields.push(format!("название → {}", v.as_deref().unwrap_or("—")));
    }
    if let Some(v) = &patch.deep {
        fields.push(format!("глубина → {}", v.as_deref().unwrap_or("—")));
    }
    if let Some(v) = &patch.filters {
        fields.push(format!("фильтры → {}", v.as_deref().unwrap_or("—")));
    }
    if let Some(v) = &patch.debit {
        fields.push(format!("дебит → {}", v.as_deref().unwrap_or("—")));
    }
    if let Some(v) = &patch.comments {
        fields.push(format!("комментарии → {}", v.as_deref().unwrap_or("—")));
    }
    if let Some(v) = &patch.color {
        fields.push(format!("цвет → {v}"));
    }
    format!("Обновить «{name}»: {}", fields.join("; "))
}

async fn stage_create_point(
    db: &DatabaseConnection,
    geocoder: &Geocoder,
    user_prompt: &str,
    args: &Value,
    session: &mut ChatToolSession,
) -> Result<Value> {
    if session.actions.len() >= MAX_ACTIONS {
        return Err(bad("Достигнут лимит 100 предложений за один запрос."));
    }
    let (pt, geocode_note) = build_point_from_args(db, geocoder, args, Some(user_prompt)).await?;
    let label = pt.name.as_deref().unwrap_or("Без названия");
    let summary = format!("Добавить «{label}» ({:.6}, {:.6})", pt.lat, pt.lng);
    if let Some(note) = geocode_note.clone() {
        session.notes.push(note);
    }
    session.points.push(pt.clone());
    session.actions.push(ChatAction::Create {
        point: pt.clone(),
        summary: summary.clone(),
    });
    Ok(json!({
        "status": "proposed_pending_user_confirmation",
        "summary": summary,
        "point": compact_point(&pt),
        "geocode_note": geocode_note,
    }))
}

async fn stage_update_point(
    db: &DatabaseConnection,
    args: &Value,
    session: &mut ChatToolSession,
) -> Result<Value> {
    if session.actions.len() >= MAX_ACTIONS {
        return Err(bad("Достигнут лимит 100 предложений за один запрос."));
    }
    let id = args
        .get("point_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| bad("Укажите point_id."))?;
    let model = point::Entity::find_by_id(id)
        .one(db)
        .await?
        .ok_or_else(|| bad(&format!("Точка «{id}» не найдена.")))?;
    let mut preview = Point::from(model);
    let patch = parse_patch_from_args(args)?;
    let label = preview.name.clone().unwrap_or_else(|| preview.id.clone());
    apply_patch(&mut preview, &patch)?;
    let summary = describe_patch(&label, &patch);
    session.record_focus(std::slice::from_ref(&preview.id));
    session.actions.push(ChatAction::Update {
        point_id: preview.id.clone(),
        point_name: Some(label),
        patch,
        summary: summary.clone(),
    });
    Ok(json!({
        "status": "proposed_pending_user_confirmation",
        "summary": summary,
        "preview": compact_point(&preview),
    }))
}

async fn stage_recolor_points(
    db: &DatabaseConnection,
    args: &Value,
    session: &mut ChatToolSession,
) -> Result<Value> {
    if session.actions.len() >= MAX_ACTIONS {
        return Err(bad("Достигнут лимит 100 предложений за один запрос."));
    }
    let color = args
        .get("color")
        .and_then(Value::as_str)
        .ok_or_else(|| bad("Укажите HEX-цвет color."))?;
    let color = normalize_color_strict(color)?;
    let raw_ids = args
        .get("point_ids")
        .and_then(Value::as_array)
        .ok_or_else(|| bad("Укажите массив point_ids."))?;
    let mut ids = Vec::new();
    let mut seen = HashSet::new();
    for v in raw_ids {
        let Some(id) = v.as_str().map(str::trim).filter(|s| !s.is_empty()) else {
            continue;
        };
        if !seen.insert(id.to_string()) {
            continue;
        }
        if point::Entity::find_by_id(id).one(db).await?.is_none() {
            return Err(bad(&format!("Точка «{id}» не найдена.")));
        }
        ids.push(id.to_string());
    }
    if ids.is_empty() {
        return Err(bad("Список point_ids пуст."));
    }
    let summary = format!("Перекрасить {} точ. в цвет {color}", ids.len());
    session.record_focus(&ids);
    session.actions.push(ChatAction::Recolor {
        point_ids: ids.clone(),
        color: color.clone(),
        summary: summary.clone(),
    });
    Ok(json!({
        "status": "proposed_pending_user_confirmation",
        "summary": summary,
        "point_ids": ids,
        "color": color,
    }))
}

async fn stage_delete_point(
    db: &DatabaseConnection,
    args: &Value,
    session: &mut ChatToolSession,
) -> Result<Value> {
    if session.actions.len() >= MAX_ACTIONS {
        return Err(bad("Достигнут лимит 100 предложений за один запрос."));
    }
    let id = args
        .get("point_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| bad("Укажите point_id."))?;
    let model = point::Entity::find_by_id(id)
        .one(db)
        .await?
        .ok_or_else(|| bad(&format!("Точка «{id}» не найдена.")))?;
    let pt = Point::from(model);
    let label = pt.name.clone().unwrap_or_else(|| pt.id.clone());
    let summary = format!("Удалить точку «{label}» ({:.6}, {:.6})", pt.lat, pt.lng);
    session.record_focus(std::slice::from_ref(&pt.id));
    session.actions.push(ChatAction::Delete {
        point_id: pt.id.clone(),
        point_name: Some(label),
        summary: summary.clone(),
    });
    Ok(json!({
        "status": "proposed_pending_user_confirmation",
        "summary": summary,
        "point": compact_point(&pt),
    }))
}

async fn tool_create_point_direct(
    db: &DatabaseConnection,
    geocoder: &Geocoder,
    args: &Value,
) -> Result<Value> {
    let (pt, geocode_note) = build_point_from_args(db, geocoder, args, None).await?;
    let result = apply_chat_actions(
        db,
        vec![ChatAction::Create {
            point: pt,
            summary: String::new(),
        }],
    )
    .await?;
    Ok(json!({
        "created": result.created.first().map(compact_point),
        "geocode_note": geocode_note,
    }))
}

async fn tool_update_point_direct(db: &DatabaseConnection, args: &Value) -> Result<Value> {
    let id = args
        .get("point_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| bad("Укажите point_id."))?
        .to_string();
    let patch = parse_patch_from_args(args)?;
    let result = apply_chat_actions(
        db,
        vec![ChatAction::Update {
            point_id: id,
            point_name: None,
            patch,
            summary: String::new(),
        }],
    )
    .await?;
    Ok(json!({
        "updated": result.updated.first().map(compact_point),
    }))
}

async fn tool_recolor_points_direct(db: &DatabaseConnection, args: &Value) -> Result<Value> {
    let color = args
        .get("color")
        .and_then(Value::as_str)
        .ok_or_else(|| bad("Укажите color."))?;
    let color = normalize_color_strict(color)?;
    let ids: Vec<String> = args
        .get("point_ids")
        .and_then(Value::as_array)
        .ok_or_else(|| bad("Укажите массив point_ids."))?
        .iter()
        .filter_map(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
        .collect();
    let result = apply_chat_actions(
        db,
        vec![ChatAction::Recolor {
            point_ids: ids,
            color: color.clone(),
            summary: String::new(),
        }],
    )
    .await?;
    Ok(json!({
        "recolored_count": result.recolored.len(),
        "point_ids": result.recolored,
        "color": color,
    }))
}

async fn tool_delete_point_direct(db: &DatabaseConnection, args: &Value) -> Result<Value> {
    let id = args
        .get("point_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| bad("Укажите point_id."))?
        .to_string();
    let result = apply_chat_actions(
        db,
        vec![ChatAction::Delete {
            point_id: id,
            point_name: None,
            summary: String::new(),
        }],
    )
    .await?;
    Ok(json!({
        "deleted": result.deleted,
    }))
}

fn opt_string_arg(val: Option<&Value>) -> Option<String> {
    match val {
        None | Some(Value::Null) => None,
        Some(Value::String(s)) => {
            let trimmed = s.trim();
            if trimmed.is_empty() {
                None
            } else {
                Some(trimmed.to_string())
            }
        }
        Some(Value::Number(n)) => Some(n.to_string()),
        Some(Value::Bool(b)) => Some(b.to_string()),
        _ => None,
    }
}

fn normalize_color_strict(raw: &str) -> Result<String> {
    let trimmed = raw.trim();
    let hex = trimmed.strip_prefix('#').unwrap_or("");
    if !matches!(hex.len(), 3 | 6) || !hex.bytes().all(|c| c.is_ascii_hexdigit()) {
        return Err(bad("Цвет должен быть в формате HEX (#RGB или #RRGGBB)."));
    }
    Ok(trimmed.to_lowercase())
}

fn extract_first_number(raw: &str) -> Option<f64> {
    let m = FIRST_NUMBER.find(raw)?;
    m.as_str()
        .replace(',', ".")
        .parse::<f64>()
        .ok()
        .filter(|v| v.is_finite())
}

fn extract_depth_m(raw: &str) -> Option<f64> {
    let n = extract_first_number(raw)?;
    if n > 0.0 && n < 20_000.0 {
        Some(n)
    } else {
        None
    }
}

/// Depth-based marker color palette used for AI-created and AI-imported points:
/// - 0..=50 m: green (#2ed573)
/// - >50..=80 m (incl. 70–80 m): blue (#4361ee)
/// - >80..=110 m: purple (#a55eea)
/// - >110 m: orange (#ffa502)
pub(crate) fn color_for_depth(deep: Option<&str>) -> Option<&'static str> {
    let n = deep.and_then(extract_first_number)?;
    if !(0.0..20_000.0).contains(&n) {
        return None;
    }
    Some(if n <= 50.0 {
        "#2ed573"
    } else if n <= 80.0 {
        "#4361ee"
    } else if n <= 110.0 {
        "#a55eea"
    } else {
        "#ffa502"
    })
}

fn round2(v: f64) -> f64 {
    (v * 100.0).round() / 100.0
}

fn haversine_km(lat1: f64, lng1: f64, lat2: f64, lng2: f64) -> f64 {
    const R_KM: f64 = 6371.0088;
    let dlat = (lat2 - lat1).to_radians();
    let dlng = (lng2 - lng1).to_radians();
    let a = (dlat / 2.0).sin().powi(2)
        + lat1.to_radians().cos() * lat2.to_radians().cos() * (dlng / 2.0).sin().powi(2);
    2.0 * R_KM * a.sqrt().asin()
}
