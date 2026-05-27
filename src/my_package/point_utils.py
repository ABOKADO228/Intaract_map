"""Общие правила нормализации точек, используемые БД и GDDF-импортом."""

import re

from typing import Iterable, Optional


DEFAULT_POINT_COLOR = "#4361ee"
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?$")


def normalize_file_name(file_name) -> Optional[str]:
    if not file_name:
        return None

    normalized = str(file_name).strip()
    if not normalized:
        return None

    if normalized.lower() in {"null", "none", "nan"}:
        return None

    return normalized


def safe_file_basename(file_name) -> Optional[str]:
    normalized = normalize_file_name(file_name)
    if not normalized:
        return None

    candidate = normalized.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not candidate or candidate in {".", ".."}:
        return None

    return candidate


def clean_file_list(file_names: Iterable | None) -> list[str]:
    cleaned: list[str] = []
    for name in file_names or []:
        normalized = normalize_file_name(name)
        if normalized and normalized not in cleaned:
            cleaned.append(normalized)
    return cleaned


def optional_text(value) -> Optional[str]:
    if value is None:
        return None

    return str(value)


def normalize_color(color) -> str:
    normalized = str(color or "").strip()
    return normalized if HEX_COLOR_RE.match(normalized) else DEFAULT_POINT_COLOR


def point_identity_key(point_data: dict):
    try:
        lat = round(float(point_data.get("lat")), 7)
        lng = round(float(point_data.get("lng")), 7)
    except (TypeError, ValueError):
        return None

    name = str(point_data.get("name") or "").strip().casefold()
    return lat, lng, name
