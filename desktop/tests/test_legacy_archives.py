import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/my_package"))
from api_client import ApiClient, ApiError
from data_manager import DataManager
from gddf_archive import export_legacy_archive, open_archive_payload


class LegacyArchivesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.api = Mock()
        self.api.list_points.return_value = []
        self.manager = DataManager(self.root / "client", api=self.api)

    def old_archive(self):
        path = self.root / "old.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("backup/data.db", b"database handled only by Rust")
            archive.writestr("backup/files/отчёт.txt", b"attachment")
            archive.writestr("backup/unrelated.txt", b"ignored")
        return path

    def test_wrapped_legacy_archive_is_forwarded_to_server_without_local_db(self):
        path = self.old_archive()
        expected = {"imported": 1, "points": [{"id": "old-id"}]}
        self.api.import_legacy_archive.return_value = expected
        self.api.list_points.return_value = expected["points"]
        self.assertEqual(self.manager.import_points(path), expected)
        self.api.import_legacy_archive.assert_called_once_with(
            b"database handled only by Rust", {"отчёт.txt": b"attachment"})
        self.assertEqual(self.manager.current_data, expected["points"])
        self.assertEqual(list(self.manager.data_path.rglob("*.db")), [])
        self.api.import_points.assert_not_called()

    def test_failed_legacy_import_preserves_loaded_state_and_source(self):
        path = self.old_archive()
        before = path.read_bytes()
        self.manager.current_data = [{"id": "existing"}]
        self.api.import_legacy_archive.side_effect = ApiError("Missing attachment")
        with self.assertRaises(ApiError):
            self.manager.import_points(path)
        self.assertEqual(self.manager.current_data, [{"id": "existing"}])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.manager.data_path.rglob("*.db")), [])

    def test_legacy_export_uses_server_bundle_and_is_detected_on_import(self):
        bundle = {"database": base64.b64encode(b"SQLite server output").decode(),
                  "files": {"file.txt": base64.b64encode(b"remote bytes").decode()},
                  "points_count": 2}
        self.api.export_legacy_archive.return_value = bundle
        path = self.root / "legacy.zip"
        result = self.manager.export_archive(path, legacy=True)
        self.assertEqual((result["exported"], result["files_exported"]), (2, 1))
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(set(archive.namelist()), {"data.db", "files/file.txt"})
            self.assertEqual(archive.read("files/file.txt"), b"remote bytes")
        payload = open_archive_payload(path)
        try:
            self.assertEqual(payload.database_path.read_bytes(), b"SQLite server output")
        finally:
            payload.cleanup()
        self.api.list_points.assert_called_once()  # Only constructor; export gets its own server snapshot.

    def test_new_export_reads_server_even_with_stale_or_extra_cached_files(self):
        self.api.list_points.return_value = [{"id": "point", "lat": 1, "lng": 2,
                                              "fileName": "file.txt", "fileNames": ["file.txt"]}]
        self.api.download_file.return_value = b"server current"
        (self.manager.file_dir / "file.txt").write_bytes(b"stale cache")
        (self.manager.file_dir / "unrelated.txt").write_bytes(b"local only")
        path = self.root / "new.zip"
        self.manager.export_archive(path)
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.read("files/file.txt"), b"server current")
            self.assertNotIn("files/unrelated.txt", archive.namelist())
            self.assertEqual(json.loads(archive.read("points.gddf"))["version"], 1)

    def test_ambiguous_archive_is_rejected(self):
        path = self.root / "ambiguous.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("data.db", b"old")
            archive.writestr("points.gddf", "{}")
        with self.assertRaisesRegex(ValueError, "несколько"):
            self.manager.import_points(path)
        self.api.import_legacy_archive.assert_not_called()

    def test_database_and_gddf_attachments_are_not_confused_with_archive_payload(self):
        path = self.root / "attachments.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("backup/data.db", b"database")
            archive.writestr("backup/files/data.db", b"attached database")
            archive.writestr("backup/files/points.gddf", b"attached GDDF")
        payload = open_archive_payload(path)
        try:
            self.assertEqual(payload.database_path.read_bytes(), b"database")
            self.assertEqual((payload.files_root / "data.db").read_bytes(), b"attached database")
        finally:
            payload.cleanup()

    def test_rar_traversal_is_rejected_before_extraction(self):
        with patch("gddf_archive._find_7z", return_value=Path("7z")), \
             patch("gddf_archive._run_archive_tool", return_value="Path = ..\\outside\n") as tool:
            with self.assertRaisesRegex(ValueError, "Небезопасный"):
                self.manager.import_points(self.root / "unsafe.rar")
        self.assertEqual(tool.call_count, 1)  # Only listing; extraction was never started.

    def test_failed_archive_write_does_not_replace_existing_export(self):
        path = self.root / "old.rar"
        path.write_bytes(b"previous archive")
        with patch("gddf_archive._find_rar_writer", return_value=None):
            with self.assertRaises(ValueError):
                export_legacy_archive(path, {"database": "", "files": {}})
        self.assertEqual(path.read_bytes(), b"previous archive")

    def test_http_client_encodes_sqlite_and_attachments_and_uses_legacy_routes(self):
        client = ApiClient()
        client.request = Mock(return_value={"imported": 1})
        self.assertEqual(client.import_legacy_archive(b"db", {"file": b"bytes"}), {"imported": 1})
        client.request.assert_called_once_with("POST", "/archives/legacy/import", payload={
            "database": "ZGI=", "files": {"file": "Ynl0ZXM="}})
        client.request.reset_mock()
        client.export_legacy_archive()
        client.request.assert_called_once_with("GET", "/archives/legacy/export")
