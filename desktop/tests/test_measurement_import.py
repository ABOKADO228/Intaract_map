import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src/my_package"
sys.path.insert(0, str(PACKAGE_ROOT))
from measurement_import import is_supported_measurement_file
from data_manager import DataManager
from map_app import MapApp

class MeasurementImportTest(unittest.TestCase):
    def test_measurement_button_routes_files_to_ai_without_creating_points(self):
        window = Mock()
        paths = ["a.car", "b.CAR"]
        MapApp._import_measurement_files(window, paths)
        window.open_assistant.assert_called_once_with(attachments=paths)
        window.data_manager.import_measurement_files.assert_not_called()

    def test_only_file_selection_remains_not_a_local_point_parser(self):
        self.assertTrue(is_supported_measurement_file("a.CAR"))
        self.assertFalse(is_supported_measurement_file("a.GIS"))
        self.assertFalse(is_supported_measurement_file("a.las"))
        self.assertFalse(is_supported_measurement_file("a.pdf"))
        self.assertFalse(hasattr(DataManager, "import_measurement_files"))

if __name__ == "__main__":
    unittest.main()
