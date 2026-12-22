import os
import runpy
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch


PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "my_package"


class StartupEncodingTest(unittest.TestCase):
    def test_login_precedes_map_and_local_error_can_retry_with_selected_address(self):
        namespace = runpy.run_path(str(PACKAGE_ROOT / "Карта скважин.py"), run_name="settings_startup_test")
        from api_client import ApiError
        values = {"server_url": "https://new.example", "server_token": "new-token", "carto_key": "", "remember_keys": False}
        dialog = Mock(settings=values)
        dialog.exec_.return_value = 1
        manager = Mock()
        constructor = Mock(side_effect=[ApiError("Unavailable"), manager])
        window = Mock()
        window.relogin = False
        app = Mock()
        app.exec_.return_value = 0
        with patch.dict(namespace["main"].__globals__, {
            "QApplication": Mock(return_value=app), "DataManager": constructor,
            "LoginDialog": Mock(return_value=dialog), "MapApp": Mock(return_value=window),
            "ensure_offline_assets": Mock(),
            "server_cache_dir": Mock(return_value=PACKAGE_ROOT / "data/test-cache"),
        }), patch("PyQt5.QtWidgets.QMessageBox.warning"):
            self.assertEqual(namespace["main"](), 0)
        self.assertEqual(constructor.call_count, 2)
        self.assertIs(constructor.call_args.kwargs["api"].remote, dialog.api)
        self.assertEqual(dialog.exec_.call_count, 2)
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
