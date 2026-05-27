import json
import sys
import unittest
import zipfile
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = PROJECT_ROOT / "src" / "my_package"
sys.path.insert(0, str(PACKAGE_ROOT))

from data_manager import DataManager  # noqa: E402


class GddfImportExportTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = PROJECT_ROOT / "tests" / "_tmp" / self._testMethodName
        if self.temp_dir.exists():
            self._remove_tree(self.temp_dir)
        self.temp_dir.mkdir(parents=True)

    def tearDown(self):
        self._remove_tree(self.temp_dir)
        temp_root = PROJECT_ROOT / "tests" / "_tmp"
        if temp_root.exists() and not any(temp_root.iterdir()):
            temp_root.rmdir()

    @staticmethod
    def _remove_tree(path: Path):
        if not path.exists():
            return

        root = (PROJECT_ROOT / "tests" / "_tmp").resolve()
        target = path.resolve()
        if root != target and root not in target.parents:
            raise RuntimeError(f"Refusing to remove outside test temp dir: {target}")

        for child in sorted(target.rglob("*"), reverse=True):
            if child.is_file():
                child.unlink()
            else:
                child.rmdir()
        target.rmdir()

    def test_export_and_import_skips_existing_points(self):
        source_dir = self.temp_dir / "source"
        target_dir = self.temp_dir / "target"
        export_file = self.temp_dir / "points.gddf"

        source = DataManager(source_dir)
        source.add_point(
            {
                "lat": 59.93,
                "lng": 30.34,
                "name": "Well A",
                "deep": "100",
                "filters": "F1",
                "debit": "10",
                "comments": "First",
                "color": "#4361ee",
                "fileNames": ["report_a.docx"],
                "fileName": "report_a.docx",
            }
        )
        source.add_point(
            {
                "lat": 60.01,
                "lng": 30.45,
                "name": "Well B",
                "deep": "120",
                "filters": "",
                "debit": "",
                "comments": "",
                "color": "#ff4757",
                "fileNames": [],
                "fileName": "",
            }
        )

        self.assertEqual(source.export_points(export_file), 2)

        target = DataManager(target_dir)
        result = target.import_points(export_file)

        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(len(target.current_data), 2)

        repeat_result = target.import_points(export_file)

        self.assertEqual(repeat_result["imported"], 0)
        self.assertEqual(repeat_result["skipped"], 2)
        self.assertEqual(len(target.current_data), 2)

    def test_import_skips_natural_duplicate_with_different_id(self):
        data_dir = self.temp_dir / "data"
        import_file = self.temp_dir / "duplicate.gddf"

        manager = DataManager(data_dir)
        manager.add_point(
            {
                "lat": 59.93000001,
                "lng": 30.34000001,
                "name": "Well A",
                "deep": "",
                "filters": "",
                "debit": "",
                "comments": "",
                "color": "#4361ee",
                "fileNames": [],
                "fileName": "",
            }
        )

        payload = {
            "format": "GDDF",
            "version": 1,
            "points": [
                {
                    "id": "different-id",
                    "lat": 59.93,
                    "lng": 30.34,
                    "name": " well a ",
                    "deep": "200",
                    "filters": "",
                    "debit": "",
                    "comments": "",
                    "color": "#2ed573",
                    "fileNames": [],
                    "fileName": "",
                }
            ],
        }
        import_file.write_text(json.dumps(payload), encoding="utf-8")

        result = manager.import_points(import_file)

        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(len(manager.current_data), 1)

    def test_update_point_colors_updates_only_known_points(self):
        data_dir = self.temp_dir / "data"
        manager = DataManager(data_dir)
        first_id = manager.add_point(
            {
                "lat": 59.93,
                "lng": 30.34,
                "name": "Well A",
                "deep": "",
                "filters": "",
                "debit": "",
                "comments": "",
                "color": "#4361ee",
                "fileNames": [],
                "fileName": "",
            }
        )
        second_id = manager.add_point(
            {
                "lat": 60.01,
                "lng": 30.45,
                "name": "Well B",
                "deep": "",
                "filters": "",
                "debit": "",
                "comments": "",
                "color": "#ff4757",
                "fileNames": [],
                "fileName": "",
            }
        )

        updated = manager.update_point_colors(
            {first_id: "#2ed573", "missing-id": "#000000"}
        )

        self.assertEqual(updated, 1)
        reloaded = DataManager(data_dir)
        colors = {point["id"]: point["color"] for point in reloaded.current_data}
        self.assertEqual(colors[first_id], "#2ed573")
        self.assertEqual(colors[second_id], "#ff4757")

    def test_zip_archive_exports_imports_points_and_files(self):
        source_dir = self.temp_dir / "source"
        target_dir = self.temp_dir / "target"
        archive_file = self.temp_dir / "points_archive.zip"

        source = DataManager(source_dir)
        (source.file_dir / "report_a.docx").write_bytes(b"report-content")
        (source.file_dir / "photo_a.png").write_bytes(b"photo-content")

        source.add_point(
            {
                "lat": 59.93,
                "lng": 30.34,
                "name": "Well With Files",
                "deep": "100",
                "filters": "",
                "debit": "",
                "comments": "",
                "color": "#4361ee",
                "fileNames": ["report_a.docx", "photo_a.png"],
                "fileName": "report_a.docx",
            }
        )
        source.add_point(
            {
                "lat": 60.01,
                "lng": 30.45,
                "name": "Well Missing File",
                "deep": "",
                "filters": "",
                "debit": "",
                "comments": "",
                "color": "#ff4757",
                "fileNames": ["missing.pdf"],
                "fileName": "missing.pdf",
            }
        )

        export_result = source.export_archive(str(archive_file))

        self.assertEqual(export_result["exported"], 2)
        self.assertEqual(export_result["files_exported"], 2)
        self.assertEqual(export_result["missing_files"], 1)

        with zipfile.ZipFile(archive_file, "r") as archive:
            names = set(archive.namelist())
        self.assertIn("points.gddf", names)
        self.assertIn("manifest.json", names)
        self.assertIn("files/report_a.docx", names)
        self.assertIn("files/photo_a.png", names)

        target = DataManager(target_dir)
        import_result = target.import_points(str(archive_file))

        self.assertEqual(import_result["imported"], 2)
        self.assertEqual(import_result["files_imported"], 2)
        self.assertEqual(import_result["missing_files"], 0)
        self.assertEqual(len(target.current_data), 2)

        imported_with_files = next(
            point for point in target.current_data if point["name"] == "Well With Files"
        )
        self.assertEqual(imported_with_files["fileNames"], ["report_a.docx", "photo_a.png"])
        self.assertEqual((target.file_dir / "report_a.docx").read_bytes(), b"report-content")
        self.assertEqual((target.file_dir / "photo_a.png").read_bytes(), b"photo-content")

        repeat_result = target.import_points(str(archive_file))

        self.assertEqual(repeat_result["imported"], 0)
        self.assertEqual(repeat_result["skipped"], 2)
        self.assertEqual(repeat_result["files_imported"], 0)
        self.assertEqual(len(list(target.file_dir.iterdir())), 2)

    def test_zip_archive_rejects_unsafe_paths(self):
        data_dir = self.temp_dir / "data"
        archive_file = self.temp_dir / "unsafe.zip"

        payload = {"format": "GDDF", "version": 1, "points": []}
        with zipfile.ZipFile(archive_file, "w") as archive:
            archive.writestr("points.gddf", json.dumps(payload))
            archive.writestr("../outside.txt", "bad")

        manager = DataManager(data_dir)
        with self.assertRaises(ValueError):
            manager.import_points(str(archive_file))

    def test_zip_archive_import_renames_conflicting_files(self):
        source_dir = self.temp_dir / "source"
        target_dir = self.temp_dir / "target"
        archive_file = self.temp_dir / "points_archive.zip"

        source = DataManager(source_dir)
        (source.file_dir / "report.docx").write_bytes(b"archive-report")
        source.add_point(
            {
                "lat": 59.93,
                "lng": 30.34,
                "name": "Well With Conflict",
                "deep": "",
                "filters": "",
                "debit": "",
                "comments": "",
                "color": "#4361ee",
                "fileNames": ["report.docx"],
                "fileName": "report.docx",
            }
        )
        source.export_archive(str(archive_file))

        target = DataManager(target_dir)
        (target.file_dir / "report.docx").write_bytes(b"local-report")

        result = target.import_points(str(archive_file))

        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["files_imported"], 1)
        self.assertEqual((target.file_dir / "report.docx").read_bytes(), b"local-report")

        imported_point = target.current_data[0]
        imported_file = imported_point["fileNames"][0]
        self.assertNotEqual(imported_file, "report.docx")
        self.assertTrue(imported_file.startswith("report_import_"))
        self.assertEqual((target.file_dir / imported_file).read_bytes(), b"archive-report")

    def test_add_update_remove_reload_and_sanitize_colors(self):
        data_dir = self.temp_dir / "data"
        manager = DataManager(data_dir)

        first_id = manager.add_point(
            {
                "lat": 59.93,
                "lng": 30.34,
                "name": "Fresh A",
                "deep": "",
                "filters": "",
                "debit": "",
                "comments": "",
                "color": "bad-color",
                "fileNames": [],
                "fileName": "",
            }
        )
        second_id = manager.add_point(
            {
                "lat": 60.01,
                "lng": 30.45,
                "name": "Fresh B",
                "deep": "120",
                "filters": "",
                "debit": "",
                "comments": "",
                "color": "#ff4757",
                "fileNames": [],
                "fileName": "",
            }
        )

        self.assertEqual(len(manager.current_data), 2)
        self.assertEqual(manager.current_data[0]["color"], "#4361ee")

        updated = manager.update_point(
            second_id,
            {
                "name": "Fresh B edited",
                "deep": "130",
                "filters": "",
                "debit": "",
                "comments": "updated",
                "color": "#2ed573",
                "fileNames": [],
                "fileName": "",
            },
        )
        self.assertTrue(updated)

        reloaded = DataManager(data_dir)
        by_id = {point["id"]: point for point in reloaded.current_data}
        self.assertEqual(by_id[second_id]["name"], "Fresh B edited")
        self.assertEqual(by_id[second_id]["color"], "#2ed573")

        reloaded.remove_point(first_id)
        after_remove = DataManager(data_dir)
        self.assertEqual([point["id"] for point in after_remove.current_data], [second_id])

        after_remove.clear_all_points()
        self.assertEqual(DataManager(data_dir).current_data, [])


if __name__ == "__main__":
    unittest.main()
