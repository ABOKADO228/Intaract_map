use crate::{
    entities::point,
    error::{Result, bad},
};
use sea_orm::Set;
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::HashSet;

fn new_id() -> String {
    uuid::Uuid::new_v4().to_string()
}
fn default_color() -> String {
    "#4361ee".into()
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Point {
    #[serde(default = "new_id")]
    pub id: String,
    pub lat: f64,
    pub lng: f64,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub deep: Option<String>,
    #[serde(default)]
    pub filters: Option<String>,
    #[serde(default)]
    pub debit: Option<String>,
    #[serde(default)]
    pub comments: Option<String>,
    #[serde(default = "default_color")]
    pub color: String,
    #[serde(default)]
    pub file_name: String,
    #[serde(default)]
    pub file_names: Vec<String>,
}
impl Point {
    pub fn normalize(&mut self) -> Result<()> {
        if self.id.is_empty()
            || self.id.len() > 255
            || !self.lat.is_finite()
            || !self.lng.is_finite()
            || !(-90.0..=90.0).contains(&self.lat)
            || !(-180.0..=180.0).contains(&self.lng)
        {
            return Err(bad("Invalid point id or coordinates"));
        }
        let hex = self.color.strip_prefix('#').unwrap_or("");
        if !matches!(hex.len(), 3 | 6) || !hex.bytes().all(|c| c.is_ascii_hexdigit()) {
            self.color = default_color();
        }
        if !self.file_name.is_empty() && !self.file_names.contains(&self.file_name) {
            self.file_names.insert(0, self.file_name.clone());
        }
        let mut seen = HashSet::new();
        self.file_names
            .retain(|name| !name.is_empty() && seen.insert(name.clone()));
        for name in &self.file_names {
            validate_name(name)?;
        }
        self.file_name = self.file_names.first().cloned().unwrap_or_default();
        Ok(())
    }
    pub(crate) fn identity(&self) -> String {
        format!(
            "{:.7}|{:.7}|{}",
            self.lat,
            self.lng,
            self.name.as_deref().unwrap_or("").trim().to_lowercase()
        )
    }
    pub fn active(&self) -> point::ActiveModel {
        point::ActiveModel {
            id: Set(self.id.clone()),
            lat: Set(self.lat),
            lng: Set(self.lng),
            name: Set(self.name.clone()),
            deep: Set(self.deep.clone()),
            filters: Set(self.filters.clone()),
            debit: Set(self.debit.clone()),
            comments: Set(self.comments.clone()),
            color: Set(self.color.clone()),
            file_names: Set(json!(self.file_names)),
            identity_key: Set(self.identity()),
        }
    }
}
impl From<point::Model> for Point {
    fn from(model: point::Model) -> Self {
        let files: Vec<String> = serde_json::from_value(model.file_names).unwrap_or_default();
        Self {
            id: model.id,
            lat: model.lat,
            lng: model.lng,
            name: model.name,
            deep: model.deep,
            filters: model.filters,
            debit: model.debit,
            comments: model.comments,
            color: model.color,
            file_name: files.first().cloned().unwrap_or_default(),
            file_names: files,
        }
    }
}
pub(crate) fn validate_name(name: &str) -> Result<()> {
    if name.is_empty()
        || name.len() > 255
        || matches!(name, "." | "..")
        || name
            .chars()
            .any(|c| c.is_control() || matches!(c, '/' | '\\' | ':'))
    {
        return Err(bad("Invalid file name"));
    }
    Ok(())
}
