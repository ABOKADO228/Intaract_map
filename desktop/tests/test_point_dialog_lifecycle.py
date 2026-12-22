import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "my_package"
sys.path.insert(0, str(PACKAGE_ROOT))

from PyQt5.QtCore import QCoreApplication, QEvent  # noqa: E402
from PyQt5.QtWidgets import QApplication, QWidget  # noqa: E402
from api_fixture import DataManager  # noqa: E402
from dialog import DialogWindow  # noqa: E402
from map_app import MapApp  # noqa: E402


class BrowserStub(QWidget):
    def __init__(self):
        super().__init__()
        self._page = Mock()
        self._page.profile.return_value.httpUserAgent.return_value = "QtTestBrowser"
        self.loadFinished = Mock()

    def page(self):
        return self._page


class PointDialogLifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # These tests cover native window lifecycle without loading browser pages or the network.
        self.map_html = patch.object(MapApp, "load_map_html")
        self.form_html = patch.object(DialogWindow, "load_template")
        self.map_browser = patch("map_app.QWebEngineView", BrowserStub)
        self.form_browser = patch("dialog.QWebEngineView", BrowserStub)
        self.map_html.start()
        self.form_html.start()
        self.map_browser.start()
        self.form_browser.start()
        self.addCleanup(self.map_html.stop)
        self.addCleanup(self.form_html.stop)
        self.addCleanup(self.map_browser.stop)
        self.addCleanup(self.form_browser.stop)
        self.window = MapApp(DataManager(self.temp.name))
        self.addCleanup(self.close_windows)
        self.window.enable_add_point_mode()

    def close_windows(self):
        for widget in self.app.topLevelWidgets():
            widget.close()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_save_allows_next_point_form(self):
        self.window.add_point(59.93, 30.34)
        self.assertTrue(self.window.point_dialog_open)
        self.window.process_point_data(59.93, 30.34, {"name": "First"})
        self.assertFalse(self.window.point_dialog_open)
        self.assertTrue(self.window.point_mode)

        self.window.add_point(59.94, 30.35)
        self.assertTrue(self.window.point_dialog_open)
        self.assertTrue(self.window.dialog_window.isVisible())
        self.window.process_point_data(59.94, 30.35, {"name": "Second"})
        self.assertFalse(self.window.point_dialog_open)
        self.assertEqual(len(self.window.data_manager.current_data), 2)

    def test_map_profile_identifies_native_app_and_preserves_web_storage(self):
        profile = self.window.map_view.page().profile()
        agent = profile.setHttpUserAgent.call_args.args[0]
        self.assertTrue(agent.startswith("IntaractMap/"))
        self.assertIn("https://github.com/ABOKADO228/Intaract_map", agent)
        self.assertNotIn("Mozilla", agent)
        self.assertNotIn("QtWebEngine", agent)
        self.assertEqual(profile.setCachePath.call_args.args[0], str(Path(self.temp.name) / "webengine-http-native-v1"))
        profile.setPersistentStoragePath.assert_not_called()

    def test_cancel_closes_form_and_exits_add_mode(self):
        self.window.add_point(59.93, 30.34)
        self.window.dialog_window.close()
        self.assertFalse(self.window.point_dialog_open)
        self.assertFalse(self.window.point_mode)
        self.assertEqual(self.window.data_manager.current_data, [])

    def test_connection_change_returns_to_login_without_changing_points(self):
        self.window.point_dialog_open = False
        api = self.window.data_manager.api
        before = list(self.window.data_manager.current_data)
        with patch.object(self.window, "logout") as logout:
            self.window.open_settings()
        logout.assert_called_once()
        self.assertIs(self.window.data_manager.api, api)
        self.assertEqual(self.window.data_manager.current_data, before)

    def test_account_tabs_show_users_for_admin_and_password_change_only_for_internal(self):
        manager = self.window.data_manager
        for role, internal in [("worker", False), ("admin", False), ("admin", True)]:
            manager.api.base_url = "https://map.example"
            manager.api.identity = {"id": "fixture", "login": "fixture", "role": role, "internal": internal}
            window = MapApp(manager)
            self.assertEqual(window.tabs.isTabVisible(1), role == "admin")
            self.assertFalse(hasattr(window.users_tab, "current"))
            self.assertEqual(hasattr(window.server_tab, "current"), internal)
            self.assertEqual(window.admin_menu.menuAction().isVisible(), role == "admin")
            window.close()

    def test_export_dialog_selects_legacy_archive(self):
        manager = self.window.data_manager
        path = str(Path(self.temp.name) / "old")
        with patch("map_app.QFileDialog.getSaveFileName", return_value=(path, "Старый формат — data.db и файлы (*.zip *.rar)")), \
             patch.object(manager, "export_archive", return_value={"exported": 2, "files_exported": 1}) as export, \
             patch("map_app.QMessageBox.information"):
            self.window.export_points()
        export.assert_called_once_with(path + ".zip", legacy=True)

    def test_export_dialog_selects_new_gddf_archive_without_extension(self):
        manager = self.window.data_manager
        path = str(Path(self.temp.name) / "new")
        with patch("map_app.QFileDialog.getSaveFileName", return_value=(path, "GDDF — архив с точками и файлами (*.zip *.rar)")), \
             patch.object(manager, "export_archive", return_value={"exported": 2, "files_exported": 1}) as export, \
             patch("map_app.QMessageBox.information"):
            self.window.export_points()
        export.assert_called_once_with(path + ".zip", legacy=False)

    def test_selected_format_overrides_extension_left_from_previous_selection(self):
        manager = self.window.data_manager
        path = str(Path(self.temp.name) / "points.zip")
        with patch("map_app.QFileDialog.getSaveFileName", return_value=(path, "Geo Drilling Data Format - только точки (*.gddf)")), \
             patch.object(manager, "export_points", return_value=2) as export, \
             patch("map_app.QMessageBox.information"):
            self.window.export_points()
        export.assert_called_once_with(str(Path(path).with_suffix(".gddf")))
        with patch("map_app.QFileDialog.getSaveFileName", return_value=(str(Path(path).with_suffix(".gddf")), "Старый формат — data.db и файлы (*.zip *.rar)")), \
             patch.object(manager, "export_archive", return_value={"exported": 2}) as archive, \
             patch("map_app.QMessageBox.information"):
            self.window.export_points()
        archive.assert_called_once_with(path, legacy=True)


if __name__ == "__main__":
    unittest.main()
