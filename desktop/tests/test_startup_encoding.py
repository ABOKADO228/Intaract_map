import os
import runpy
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch


PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "my_package"


class StartupEncodingTest(unittest.TestCase):
    def test_unreachable_server_opens_settings_and_retries_with_selected_address(self):
        namespace = runpy.run_path(str(PACKAGE_ROOT / "Карта скважин.py"), run_name="settings_startup_test")
        from api_client import ApiError
        values = {"server_url": "https://new.example", "server_token": "new-token", "carto_key": "", "remember_keys": False}
        dialog = Mock(settings=values)
        dialog.exec_.return_value = 1
        manager = Mock()
        constructor = Mock(side_effect=[ApiError("Unavailable"), manager])
        window = Mock()
        app = Mock()
        app.exec_.return_value = 0
        api_constructor = Mock()
        with patch.dict(namespace["main"].__globals__, {
            "QApplication": Mock(return_value=app), "DataManager": constructor,
            "SettingsDialog": Mock(return_value=dialog), "MapApp": Mock(return_value=window),
            "ApiClient": api_constructor, "ensure_offline_assets": Mock(),
            "server_cache_dir": Mock(return_value=PACKAGE_ROOT / "data/test-cache"),
        }):
            self.assertEqual(namespace["main"](), 0)
        self.assertEqual(constructor.call_count, 2)
        api_constructor.assert_called_with("https://new.example", token="new-token")
        dialog.status.setText.assert_called_once()
        window.show.assert_called_once()

    def test_startup_with_redirected_cp1251_output(self):
        script = """
import runpy
import sys
sys.stdout.reconfigure(encoding='cp1251', errors='strict')
sys.stderr.reconfigure(encoding='cp1251', errors='strict')
sys.path.insert(0, sys.argv[1])
runpy.run_path(sys.argv[2], run_name='encoding_verification')
print('STARTUP_OK')
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", script, str(PACKAGE_ROOT), str(PACKAGE_ROOT / "Карта скважин.py")],
            capture_output=True,
            env={**os.environ, "QT_DEBUG_INFO": "1"},
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("cp1251", errors="replace"))
        self.assertIn(b"STARTUP_OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
