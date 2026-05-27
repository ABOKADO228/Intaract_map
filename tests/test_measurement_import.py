import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = PROJECT_ROOT / "src" / "my_package"
sys.path.insert(0, str(PACKAGE_ROOT))

from data_manager import DataManager  # noqa: E402
from measurement_import import GeocodeResult, parse_measurement_file  # noqa: E402


class MeasurementImportTest(unittest.TestCase):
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

    def test_parse_car_extracts_vaskelovo_name(self):
        car_file = self.temp_dir / "009_130416_васкелово_01.car"
        car_file.write_bytes(
            "\n".join(
                [
                    "Участок работ  009_130416_васкелово",
                    "Дата           13.04.2016",
                    "№ скв 009_130416_васкелово",
                    "Глубина   Гамма",
                ]
            ).encode("cp1251")
        )

        info = parse_measurement_file(car_file)

        self.assertEqual(info.file_format, "CAR")
        self.assertEqual(info.district, "Васкелово")
        self.assertIn("васкелово", info.point_name)
        self.assertIn("Васкелово", info.point_name)

    def test_import_measurement_files_creates_points_and_attachments(self):
        data_dir = self.temp_dir / "data"
        manager = DataManager(data_dir)
        car_file = self.temp_dir / "009_130416_васкелово_01.car"
        las_file = self.temp_dir / "1373.06.2022.юкки.тенистая.сергей.п.las"

        car_file.write_bytes("Участок работ  009_130416_васкелово\n".encode("cp1251"))
        las_file.write_bytes(
            "\n".join(
                [
                    "~Well Information Section",
                    "WELL. название скважины:СКВАЖИНА",
                    "LOC. :ПОЛОЖЕНИЕ",
                ]
            ).encode("cp866")
        )

        def fake_geocoder(query: str):
            lowered = query.casefold()
            if "васкелово" in lowered:
                return GeocodeResult(60.39, 30.35, source="fake")
            if "юкки" in lowered:
                return GeocodeResult(60.11, 30.28, source="fake")
            return None

        result = manager.import_measurement_files(
            [str(car_file), str(las_file)],
            geocoder=fake_geocoder,
        )

        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["files_imported"], 2)
        self.assertEqual(result["unresolved"], 0)

        names = {point["name"] for point in manager.current_data}
        self.assertTrue(any("Васкелово" in name for name in names))
        self.assertTrue(any("Юкки Тенистая" in name for name in names))
        for point in manager.current_data:
            self.assertEqual(len(point["fileNames"]), 1)
            self.assertTrue((manager.file_dir / point["fileNames"][0]).is_file())

    def test_import_measurement_file_uses_fallback_coordinates(self):
        data_dir = self.temp_dir / "data"
        manager = DataManager(data_dir)
        gis_file = self.temp_dir / "Документ1.gis"
        gis_file.write_bytes(b"\x00\x01binary data without location")

        first_result = manager.import_measurement_files(
            [str(gis_file)],
            geocoder=lambda query: None,
        )
        self.assertEqual(first_result["imported"], 0)
        self.assertEqual(first_result["unresolved"], 1)

        fallback_result = manager.import_measurement_files(
            first_result["unresolved_files"],
            geocoder=lambda query: None,
            fallback_coordinates=(59.93, 30.34),
        )

        self.assertEqual(fallback_result["imported"], 1)
        self.assertEqual(manager.current_data[0]["lat"], 59.93)
        self.assertEqual(manager.current_data[0]["lng"], 30.34)
        self.assertTrue((manager.file_dir / manager.current_data[0]["fileNames"][0]).is_file())


if __name__ == "__main__":
    unittest.main()
