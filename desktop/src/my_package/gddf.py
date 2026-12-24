"""Чтение и запись GDDF-файлов без зависимости от SQLite и PyQt."""

import json
import os
import unicodedata
import uuid
from tempfile import NamedTemporaryFile

from datetime import datetime, timezone
from typing import Optional

from point_utils import (
    DEFAULT_POINT_COLOR,
    clean_file_list,
    normalize_color,
    normalize_file_name,
    optional_text,
)


GDDF_FORMAT = "GDDF"
GDDF_VERSION = 1


def serialize_point(point_data: dict) -> dict:
    file_names = clean_file_list(point_data.get("fileNames") or [])
    fallback_file = normalize_file_name(point_data.get("fileName"))
    if fallback_file and fallback_file not in file_names:
        file_names.insert(0, fallback_file)

    primary_file = fallback_file or (file_names[0] if file_names else "")

    return {
        "id": str(point_data.get("id") or ""),
        "lat": point_data.get("lat"),
        "lng": point_data.get("lng"),
        "name": point_data.get("name"),
        "deep": point_data.get("deep"),
        "filters": point_data.get("filters"),
        "debit": point_data.get("debit"),
        "comments": point_data.get("comments"),
        "color": normalize_color(point_data.get("color") or DEFAULT_POINT_COLOR),
        "fileName": primary_file,
        "fileNames": file_names,
    }


def _is_valid_attachment_name(name: str) -> bool:
    if not isinstance(name, str) or not name or len(name.encode("utf-8")) > 255:
        return False
    if name in (".", ".."):
        return False
    return not any(unicodedata.category(ch) == "Cc" or ch in "/\\:" for ch in name)


def prepare_import_point(raw_point: dict, *, allow_paths: bool = False) -> Optional[dict]:
    """Вернуть нормализованную точку или None, если запись нельзя импортировать."""

    if not isinstance(raw_point, dict):
        return None

    try:
        lat = float(raw_point.get("lat"))
        lng = float(raw_point.get("lng"))
    except (TypeError, ValueError):
        return None

    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None

    point_id = str(raw_point.get("id") or "").strip() or str(uuid.uuid4())
    if len(point_id.encode("utf-8")) > 255:
        return None
    raw_file_names = []
    raw_primary_file = normalize_file_name(raw_point.get("fileName"))
    if raw_primary_file:
        raw_file_names.append(raw_primary_file)

    file_names_value = raw_point.get("fileNames") or []
    if isinstance(file_names_value, list):
        raw_file_names.extend(file_names_value)
    else:
        raw_file_names.append(file_names_value)

    file_names = clean_file_list(raw_file_names)
    if not allow_paths and any(not _is_valid_attachment_name(name) for name in file_names):
        return None
    primary_file = raw_primary_file or (file_names[0] if file_names else "")

    return {
        "id": point_id,
        "lat": lat,
        "lng": lng,
        "name": optional_text(raw_point.get("name")),
        "deep": optional_text(raw_point.get("deep")),
        "filters": optional_text(raw_point.get("filters")),
        "debit": optional_text(raw_point.get("debit")),
        "comments": optional_text(raw_point.get("comments")),
        "color": normalize_color(raw_point.get("color")),
        "fileName": primary_file,
        "fileNames": file_names,
    }


def read_gddf_points(file_path: str) -> list[dict]:
    """Прочитать список сырых точек из поддерживаемого GDDF-файла."""

    with open(file_path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)

    if not isinstance(payload, dict):
        raise ValueError("Файл GDDF должен содержать JSON-объект.")

    if payload.get("format") != GDDF_FORMAT:
        raise ValueError("Файл не является поддерживаемым GDDF-файлом.")

    if payload.get("version") != GDDF_VERSION:
        raise ValueError(f"Версия GDDF {payload.get('version')} не поддерживается.")

    points = payload.get("points")
    if not isinstance(points, list):
        raise ValueError("В GDDF-файле отсутствует список точек.")

    return points


def write_gddf_file(file_path: str, points: list[dict]) -> int:
    """Записать точки в GDDF и вернуть количество экспортированных записей."""

    export_path = os.fspath(file_path)
    export_dir = os.path.dirname(os.path.abspath(export_path))
    if export_dir:
        os.makedirs(export_dir, exist_ok=True)

    payload = {
        "format": GDDF_FORMAT,
        "version": GDDF_VERSION,
        "exportedAt": datetime.now(timezone.utc).isoformat(),
        "points": [serialize_point(point) for point in points],
    }

    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=export_dir,
                                prefix=".gddf-", suffix=".tmp", delete=False) as handle:
            temporary = handle.name
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, export_path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)

    return len(payload["points"])
