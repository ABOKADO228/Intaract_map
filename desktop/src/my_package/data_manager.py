import os
import shutil
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from typing import Dict, List, Optional

from config import DATA_DIR
from api_client import ApiClient
from gddf_archive import export_legacy_archive, export_points_archive, is_archive_path, open_archive_payload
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
    def __init__(self, data_path: Optional[str] = None, api=None):
        self.data_path = Path(data_path or DATA_DIR)
        self.file_dir = self.data_path / "files"
        self.file_dir.mkdir(parents=True, exist_ok=True)
        self.api = api or ApiClient()
        self.current_data: List[dict] = []
        self.load_data()

    @staticmethod
    def _normalize_file_name(file_name: Optional[str]) -> Optional[str]:
        return normalize_file_name(file_name)

    def _clean_file_list(self, file_names: List[str]) -> List[str]:
        return clean_file_list(file_names)

    @staticmethod
    def _point_identity_key(point_data: dict):
        return point_identity_key(point_data)

    def load_data(self) -> None:
        self.current_data = self.api.list_points()

    def _upload_attachments(self, point: dict) -> dict:
        point = dict(point)
        names = self._clean_file_list(point.get("fileNames") or [point.get("fileName")])
        uploaded = []
        for name in names:
            safe_name = safe_file_basename(name)
            if not safe_name or safe_name != name:
                raise ValueError("Invalid attachment name")
            local = self.file_dir / name
            if local.is_file():
                remote_name = self.api.upload_file(name, local.read_bytes())
                if remote_name != name:
                    shutil.copy2(local, self.file_dir / remote_name)
                name = remote_name
            uploaded.append(name)
        point["fileNames"] = uploaded
        point["fileName"] = uploaded[0] if uploaded else ""
        point["color"] = normalize_color(point.get("color"))
        return point

    def ensure_attachment(self, name: str) -> Optional[Path]:
        safe_name = safe_file_basename(name)
        if not safe_name or safe_name != name:
            return None
        local = self.file_dir / name
        if not local.is_file():
            data = self.api.download_file(name)
            if data is None:
                return None
            local.write_bytes(data)
        return local

    def add_point(self, point_data: dict) -> str:
        point = self._upload_attachments({**point_data, "id": str(uuid.uuid4())})
        saved = self.api.create_point(point)
        self.current_data.append(saved)
        point_data.update(saved)
        return saved["id"]

    def remove_point(self, point_id: str) -> None:
        point = next((p for p in self.current_data if p.get("id") == point_id), None)
        if point is None:
            return
        if hasattr(type(self.api), "delete_point_from"):
            self.api.delete_point_from(point_id, point)
        else:
            self.api.delete_point(point_id)
        self.current_data = [p for p in self.current_data if p.get("id") != point_id]
        if getattr(type(self.api), 'retains_local_files', False):
            return  # Keep attachments for a conflict/retry or an in-flight operation.
        for name in point.get("fileNames", []):
            if not any(name in p.get("fileNames", []) for p in self.current_data):
                path = self.file_dir / name
                if path.is_file():
                    path.unlink()

    def update_point(self, point_id: str, updated_data: dict) -> bool:
        index = next((i for i, p in enumerate(self.current_data) if p.get("id") == point_id), None)
        if index is None:
            return False
        point = self._upload_attachments({**self.current_data[index], **updated_data, "id": point_id})
        if hasattr(type(self.api), "update_point_from"):
            saved = self.api.update_point_from(point, self.current_data[index])
        else:
            saved = self.api.update_point(point)
        self.current_data[index] = saved
        return True

    def clear_all_points(self) -> None:
        self.api.clear_points()
        self.current_data = []
        if getattr(type(self.api), 'retains_local_files', False):
            return
        for path in self.file_dir.iterdir():
            if path.is_file():
                path.unlink()

    def update_point_colors(self, color_updates: Dict[str, str]) -> int:
        updates = {key: normalize_color(color) for key, color in color_updates.items()}
        count = self.api.update_colors(updates)
        self.load_data()
        return count

    def export_points(self, file_path: str) -> int:
        self.load_data()
        return write_gddf_file(os.fspath(file_path), self.current_data)

    def export_archive(self, file_path: str, *, legacy: bool = False) -> dict:
        if legacy:
            bundle = self.api.export_legacy_archive()
            result = export_legacy_archive(file_path, bundle)
            result["exported"] = bundle["points_count"]
            return result
        self.load_data()
        # Export the current server bytes, even if this computer has an older cached file.
        with TemporaryDirectory() as directory:
            files_root = Path(directory)
            names = {name for point in self.current_data for name in point.get("fileNames", [])}
            for name in names:
                if safe_file_basename(name) != name:
                    raise ValueError("Invalid attachment name")
                data = self.api.download_file(name)
                if data is not None:
                    (files_root / name).write_bytes(data)
            return export_points_archive(file_path, self.current_data, files_root)

    def import_points(self, file_path: str) -> dict:
        if is_archive_path(file_path):
            return self.import_archive(file_path)

        raw_points = read_gddf_points(os.fspath(file_path))
        return self._import_raw_points(raw_points)

    def import_archive(self, file_path: str) -> dict:
        payload = open_archive_payload(file_path)
        try:
            if payload.database_path is not None:
                files = {path.name: path.read_bytes() for path in payload.files_root.glob("*")
                         if path.is_file()}
                result = self.api.import_legacy_archive(payload.database_path.read_bytes(), files)
                self.load_data()
                return result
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
        self.load_data()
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
            uploaded = [self._upload_attachments(point) for point in imported_points]
            accepted = self.api.import_points(uploaded)
            skipped += len(imported_points) - len(accepted)
            imported_points = accepted
            self.load_data()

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
        self.load_data()
        if not query:
            return self.current_data
        query = query.casefold()
        return [point for point in self.current_data if query in str(point.get("name") or "").casefold()]
