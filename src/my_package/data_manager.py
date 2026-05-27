import os
import shutil
import sqlite3
import uuid
from pathlib import Path

from typing import Dict, List, Optional

from config import DATA_DIR
from gddf_archive import export_points_archive, is_archive_path, open_archive_payload
from gddf import prepare_import_point, read_gddf_points, write_gddf_file
from measurement_import import (
    GeocodeResult,
    is_supported_measurement_file,
    geocode_location,
    parse_measurement_file,
    resolve_measurement_coordinates,
)
from point_utils import (
    clean_file_list,
    normalize_color,
    normalize_file_name,
    point_identity_key,
    safe_file_basename,
)


class DataManager:
    def __init__(self, data_path: Optional[str] = None):
        self.data_path = Path(data_path or DATA_DIR)
        self.file_dir = self.data_path / "files"
        self.db_path = os.path.join(self.data_path, "data.db")
        self.current_data: List[dict] = []
        self.ensure_database()
        self.load_data()

    @staticmethod
    def _normalize_file_name(file_name: Optional[str]) -> Optional[str]:
        return normalize_file_name(file_name)

    def _clean_file_list(self, file_names: List[str]) -> List[str]:
        return clean_file_list(file_names)

    @staticmethod
    def _point_identity_key(point_data: dict):
        return point_identity_key(point_data)

    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _point_from_row(self, row, attachments_map: Dict[str, List[str]]) -> dict:
        file_names = attachments_map.get(row[0], [])
        fallback_file = self._normalize_file_name(row[9])
        if not file_names and fallback_file:
            file_names = [fallback_file]

        file_names = self._clean_file_list(file_names)
        primary_file = fallback_file or (file_names[0] if file_names else "")

        return {
            "id": row[0],
            "lat": row[1],
            "lng": row[2],
            "name": row[3],
            "deep": row[4],
            "filters": row[5],
            "debit": row[6],
            "comments": row[7],
            "color": normalize_color(row[8]),
            "fileName": primary_file,
            "fileNames": file_names,
        }

    def ensure_database(self) -> None:
        os.makedirs(self.data_path, exist_ok=True)
        self.file_dir.mkdir(parents=True, exist_ok=True)

        conn = self._connect()
        cursor = conn.cursor()

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS points (
                id TEXT PRIMARY KEY,
                lat REAL,
                lng REAL,
                name TEXT,
                deep TEXT,
                filters TEXT,
                debit TEXT,
                comments TEXT,
                color TEXT,
                fileName TEXT
            )
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                point_id TEXT NOT NULL,
                file_name TEXT NOT NULL,
                FOREIGN KEY(point_id) REFERENCES points(id) ON DELETE CASCADE
            )
            """
        )

        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_points_name_nocase ON points(name COLLATE NOCASE)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_attachments_point_id ON attachments(point_id)"
        )

        conn.commit()
        conn.close()

    def _insert_point(self, cursor, point_data: dict) -> None:
        attachments = self._clean_file_list(point_data.get("fileNames") or [])
        cursor.execute(
            """INSERT OR REPLACE INTO points (
                id, lat, lng, name, deep, filters, debit, comments, color, fileName
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                point_data.get("id"),
                point_data.get("lat"),
                point_data.get("lng"),
                point_data.get("name"),
                point_data.get("deep"),
                point_data.get("filters"),
                point_data.get("debit"),
                point_data.get("comments"),
                normalize_color(point_data.get("color")),
                self._normalize_file_name(point_data.get("fileName")) or "",
            ),
        )

        cursor.execute("DELETE FROM attachments WHERE point_id = ?", (point_data.get("id"),))
        for file_name in attachments:
            cursor.execute(
                "INSERT INTO attachments (point_id, file_name) VALUES (?, ?)",
                (point_data.get("id"), file_name),
            )

    def _fetch_attachments_map(self, cursor) -> Dict[str, List[str]]:
        attachments_map: Dict[str, List[str]] = {}
        cursor.execute("SELECT point_id, file_name FROM attachments")
        for point_id, file_name in cursor.fetchall():
            normalized = self._normalize_file_name(file_name)
            if not normalized:
                continue

            if point_id not in attachments_map:
                attachments_map[point_id] = []

            if normalized not in attachments_map[point_id]:
                attachments_map[point_id].append(normalized)
        return attachments_map

    def load_data(self) -> None:
        conn = self._connect()
        cursor = conn.cursor()

        cursor.execute(
            """SELECT id, lat, lng, name, deep, filters, debit, comments, color, fileName FROM points"""
        )
        rows = cursor.fetchall()

        attachments_map = self._fetch_attachments_map(cursor)
        self.current_data = [self._point_from_row(row, attachments_map) for row in rows]

        conn.close()

    def save_data(self) -> None:
        conn = self._connect()
        cursor = conn.cursor()

        cursor.execute("DELETE FROM points")
        cursor.execute("DELETE FROM attachments")
        for point in self.current_data:
            if "id" not in point:
                point["id"] = str(uuid.uuid4())
            point["fileNames"] = self._clean_file_list(point.get("fileNames", []))
            point["fileName"] = (self._normalize_file_name(point.get("fileName")) or "")
            point["color"] = normalize_color(point.get("color"))
            self._insert_point(cursor, point)

        conn.commit()
        conn.close()

    def add_point(self, point_data: dict) -> str:
        point_data["id"] = str(uuid.uuid4())
        point_data["fileNames"] = self._clean_file_list(point_data.get("fileNames", []))
        point_data["fileName"] = (self._normalize_file_name(point_data.get("fileName")) or "")
        point_data["color"] = normalize_color(point_data.get("color"))
        self.current_data.append(point_data)

        conn = self._connect()
        cursor = conn.cursor()
        self._insert_point(cursor, point_data)
        conn.commit()
        conn.close()
        return point_data["id"]

    def remove_point(self, point_id: str) -> None:
        point = next((p for p in self.current_data if p.get("id") == point_id), None)
        if not point:
            print(f"Точка с ID {point_id} не найдена.")
            return

        file_names = self._clean_file_list(point.get("fileNames", []))
        if not file_names:
            single_file = self._normalize_file_name(point.get("fileName"))
            if single_file:
                file_names = [single_file]

        for file_name in file_names:
            can_delete_file = all(
                file_name not in p.get("fileNames", [])
                and file_name != p.get("fileName")
                for p in self.current_data
                if p.get("id") != point_id
            )

            if can_delete_file:
                try:
                    file_path = self.file_dir / file_name
                    if file_path.exists():
                        file_path.unlink()
                        print(f"Файл '{file_path}' удален.")
                except OSError as exc:
                    print(f"Ошибка при удалении файла: {exc}")

        self.current_data = [p for p in self.current_data if p.get("id") != point_id]

        conn = self._connect()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM attachments WHERE point_id = ?", (point_id,))
        cursor.execute("DELETE FROM points WHERE id = ?", (point_id,))
        conn.commit()
        conn.close()

    def update_point(self, point_id: str, updated_data: dict) -> bool:
        point_index = next(
            (index for index, point in enumerate(self.current_data) if point.get("id") == point_id),
            None,
        )

        if point_index is None:
            print(f"Точка с ID {point_id} не найдена.")
            return False

        normalized_files = self._clean_file_list(updated_data.get("fileNames", []))
        normalized_primary = self._normalize_file_name(updated_data.get("fileName"))

        updated_point = {
            **self.current_data[point_index],
            **updated_data,
            "id": point_id,
            "fileNames": normalized_files,
            "fileName": normalized_primary or (normalized_files[0] if normalized_files else ""),
            "color": normalize_color(
                updated_data.get("color", self.current_data[point_index].get("color"))
            ),
        }

        self.current_data[point_index] = updated_point

        conn = self._connect()
        cursor = conn.cursor()
        self._insert_point(cursor, updated_point)
        conn.commit()
        conn.close()
        return True

    def clear_all_points(self) -> None:
        self.current_data = []
        conn = self._connect()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM attachments")
        cursor.execute("DELETE FROM points")
        conn.commit()
        conn.close()
        self._remove_all_attachment_files()

    def _remove_all_attachment_files(self) -> None:
        for file_path in self.file_dir.iterdir():
            if not file_path.is_file():
                continue

            try:
                file_path.unlink()
            except OSError as exc:
                print(f"Ошибка при удалении файла '{file_path}': {exc}")

    def update_points(self, points_data: List[dict]) -> None:
        self.current_data = points_data
        self.save_data()

    def update_point_colors(self, color_updates: Dict[str, str]) -> int:
        if not color_updates:
            return 0

        valid_updates = {}
        for point in self.current_data:
            point_id = point.get("id")
            if point_id in color_updates:
                color = normalize_color(color_updates[point_id])
                point["color"] = color
                valid_updates[point_id] = color

        if valid_updates:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.executemany(
                "UPDATE points SET color = ? WHERE id = ?",
                [(color, point_id) for point_id, color in valid_updates.items()],
            )
            conn.commit()
            conn.close()

        return len(valid_updates)

    def export_points(self, file_path: str) -> int:
        return write_gddf_file(os.fspath(file_path), self.current_data)

    def export_archive(self, file_path: str) -> dict:
        return export_points_archive(file_path, self.current_data, self.file_dir)

    def import_points(self, file_path: str) -> dict:
        if is_archive_path(file_path):
            return self.import_archive(file_path)

        raw_points = read_gddf_points(os.fspath(file_path))
        return self._import_raw_points(raw_points)

    def import_archive(self, file_path: str) -> dict:
        payload = open_archive_payload(file_path)
        try:
            return self._import_raw_points(payload.raw_points, payload.files_root)
        finally:
            payload.cleanup()

    def import_measurement_files(
        self,
        file_paths: List[str],
        geocoder=None,
        fallback_coordinates: Optional[tuple[float, float]] = None,
    ) -> dict:
        imported_points: List[dict] = []
        unresolved_files: List[str] = []
        invalid_files: List[dict] = []
        files_imported = 0

        if geocoder is None:
            cache_path = self.data_path / "geocode_cache.json"

            def geocoder(query: str) -> Optional[GeocodeResult]:
                return geocode_location(query, cache_path=cache_path)

        for raw_path in file_paths:
            source_path = Path(raw_path)
            if not is_supported_measurement_file(source_path):
                invalid_files.append(
                    {"file": str(source_path), "error": "Неподдерживаемый формат"}
                )
                continue

            try:
                info = parse_measurement_file(source_path)
                info = resolve_measurement_coordinates(
                    info,
                    geocoder=geocoder,
                    fallback_coordinates=fallback_coordinates,
                )
            except Exception as exc:
                invalid_files.append({"file": str(source_path), "error": str(exc)})
                continue

            if info.lat is None or info.lng is None:
                unresolved_files.append(str(source_path))
                continue

            local_name = self._copy_imported_attachment(source_path)
            point_data = {
                "lat": info.lat,
                "lng": info.lng,
                "name": info.point_name,
                "deep": "",
                "filters": "",
                "debit": "",
                "comments": self._measurement_import_comment(info),
                "color": "#2ed573",
                "fileNames": [local_name],
                "fileName": local_name,
            }
            point_id = self.add_point(point_data)
            point_data["id"] = point_id
            imported_points.append(point_data)
            files_imported += 1

        return {
            "total": len(file_paths),
            "imported": len(imported_points),
            "skipped": 0,
            "invalid": len(invalid_files),
            "files_imported": files_imported,
            "missing_files": 0,
            "points": imported_points,
            "unresolved": len(unresolved_files),
            "unresolved_files": unresolved_files,
            "invalid_files": invalid_files,
        }

    def _copy_imported_attachment(self, source_path: Path) -> str:
        local_name = self._available_attachment_name(source_path.name)
        shutil.copy2(source_path, self.file_dir / local_name)
        return local_name

    @staticmethod
    def _measurement_import_comment(info) -> str:
        lines = [
            f"Импортирован файл формата {info.file_format}.",
            f"Исходный файл: {info.file_path.name}",
        ]
        if info.district:
            lines.append(f"Район/место: {info.district}")
        if info.coordinate_source:
            lines.append(f"Источник координат: {info.coordinate_source}")
        if info.encoding:
            lines.append(f"Кодировка файла: {info.encoding}")
        return "\n".join(lines)

    def _import_raw_points(
        self,
        raw_points: list[dict],
        archive_files_root: Optional[Path] = None,
    ) -> dict:
        existing_ids = {
            str(point.get("id"))
            for point in self.current_data
            if point.get("id") is not None
        }
        existing_keys = {
            key
            for key in (self._point_identity_key(point) for point in self.current_data)
            if key is not None
        }
        imported_ids = set()
        imported_keys = set()
        imported_points: List[dict] = []
        skipped = 0
        invalid = 0
        files_imported = 0
        missing_files = 0
        copied_files: Dict[str, str] = {}

        for raw_point in raw_points:
            point = prepare_import_point(raw_point)
            if point is None:
                invalid += 1
                continue

            point_id = point["id"]
            point_key = self._point_identity_key(point)
            is_duplicate = (
                point_id in existing_ids
                or point_id in imported_ids
                or (point_key is not None and point_key in existing_keys)
                or (point_key is not None and point_key in imported_keys)
            )

            if is_duplicate:
                skipped += 1
                continue

            if archive_files_root is not None:
                attachment_result = self._copy_archive_attachments(
                    point, archive_files_root, copied_files
                )
                point["fileNames"] = attachment_result["file_names"]
                point["fileName"] = (
                    attachment_result["file_names"][0]
                    if attachment_result["file_names"]
                    else ""
                )
                files_imported += attachment_result["imported"]
                missing_files += attachment_result["missing"]

            imported_points.append(point)
            imported_ids.add(point_id)
            if point_key is not None:
                imported_keys.add(point_key)

        if imported_points:
            conn = self._connect()
            cursor = conn.cursor()
            for point in imported_points:
                self._insert_point(cursor, point)
            conn.commit()
            conn.close()
            self.current_data.extend(imported_points)

        return {
            "total": len(raw_points),
            "imported": len(imported_points),
            "skipped": skipped,
            "invalid": invalid,
            "files_imported": files_imported,
            "missing_files": missing_files,
            "points": imported_points,
        }

    def _copy_archive_attachments(
        self,
        point: dict,
        archive_files_root: Path,
        copied_files: Dict[str, str],
    ) -> dict:
        imported = 0
        missing = 0
        local_file_names: list[str] = []

        for raw_file_name in self._clean_file_list(point.get("fileNames", [])):
            source_name = safe_file_basename(raw_file_name)
            if not source_name:
                missing += 1
                continue

            if source_name in copied_files:
                local_name = copied_files[source_name]
                if local_name not in local_file_names:
                    local_file_names.append(local_name)
                continue

            source_path = archive_files_root / source_name
            if not source_path.is_file():
                missing += 1
                continue

            local_name = self._available_attachment_name(source_name)
            shutil.copy2(source_path, self.file_dir / local_name)
            copied_files[source_name] = local_name
            imported += 1

            if local_name not in local_file_names:
                local_file_names.append(local_name)

        return {
            "file_names": local_file_names,
            "imported": imported,
            "missing": missing,
        }

    def _available_attachment_name(self, file_name: str) -> str:
        safe_name = safe_file_basename(file_name) or f"file_{uuid.uuid4().hex[:8]}"
        target = self.file_dir / safe_name
        if not target.exists():
            return safe_name

        path = Path(safe_name)
        while True:
            candidate = f"{path.stem}_import_{uuid.uuid4().hex[:8]}{path.suffix}"
            if not (self.file_dir / candidate).exists():
                return candidate

    def search_points(self, query: Optional[str]) -> List[dict]:
        if not query:
            return self.current_data

        conn = self._connect()
        cursor = conn.cursor()
        cursor.execute(
            """SELECT id, lat, lng, name, deep, filters, debit, comments, color, fileName FROM points
            WHERE name LIKE ? COLLATE NOCASE""",
            (f"%{query}%",),
        )

        rows = cursor.fetchall()
        attachments_map = self._get_attachments_for_ids(cursor, [row[0] for row in rows])
        conn.close()

        return [self._point_from_row(row, attachments_map) for row in rows]

    def _get_attachments_for_ids(
        self, cursor, point_ids: List[str]
    ) -> Dict[str, List[str]]:
        attachments: Dict[str, List[str]] = {}
        if not point_ids:
            return attachments

        placeholders = ",".join("?" for _ in point_ids)
        cursor.execute(
            f"SELECT point_id, file_name FROM attachments WHERE point_id IN ({placeholders})",
            point_ids,
        )

        for point_id, file_name in cursor.fetchall():
            normalized = self._normalize_file_name(file_name)
            if not normalized:
                continue

            if point_id not in attachments:
                attachments[point_id] = []

            if normalized not in attachments[point_id]:
                attachments[point_id].append(normalized)

        return attachments
