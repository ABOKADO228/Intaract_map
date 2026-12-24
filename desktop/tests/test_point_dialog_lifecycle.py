import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "my_package"
sys.path.insert(0, str(PACKAGE_ROOT))

from PyQt5.QtCore import QCoreApplication, QEvent, Qt  # noqa: E402
from PyQt5.QtTest import QTest  # noqa: E402
from PyQt5.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402
from api_fixture import DataManager  # noqa: E402
from api_client import ApiError  # noqa: E402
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

    def test_header_uses_the_release_icon(self):
        mark = self.window.findChild(QLabel, "brandMark")
        self.assertEqual(mark.text(), "")
        self.assertFalse(mark.pixmap().isNull())
        self.assertEqual(self.window.findChild(QLabel, "brandCaption").text(), "Рабочее пространство")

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

    def test_edit_requests_reuse_open_form_and_save_the_original_point(self):
        first_id = self.window.data_manager.add_point({"name": "First", "lat": 1, "lng": 2})
        second_id = self.window.data_manager.add_point({"name": "Second", "lat": 3, "lng": 4})
        self.window.edit_point(first_id)
        editor = self.window.edit_dialog
        self.window.edit_point(first_id)
        self.window.edit_point(second_id)
        self.assertIs(self.window.edit_dialog, editor)
        self.assertEqual(len([w for w in self.app.topLevelWidgets() if isinstance(w, DialogWindow) and w.isVisible()]), 1)
        with patch.object(self.window.data_manager, "update_point", side_effect=ApiError("Offline")), patch("map_app.QMessageBox.warning"):
            self.window.process_point_edit(first_id, {"name": "Edited"})
        self.assertIs(self.window.active_point_dialog, editor)
        self.assertTrue(self.window.point_dialog_open)
        self.window.process_point_edit(first_id, {"name": "Edited"})
        self.assertFalse(self.window.point_dialog_open)
        points = {p["id"]: p["name"] for p in self.window.data_manager.current_data}
        self.assertEqual(points, {first_id: "Edited", second_id: "Second"})
        self.window.edit_point(second_id)
        self.assertIsNot(self.window.edit_dialog, editor)

    def test_add_and_edit_share_one_form_and_closing_releases_it(self):
        point_id = self.window.data_manager.add_point({"name": "Existing", "lat": 1, "lng": 2})
        self.window.add_point_from_double_click(59.93, 30.34)
        creation = self.window.dialog_window
        self.window.edit_point(point_id)
        self.assertEqual(len([w for w in self.app.topLevelWidgets() if isinstance(w, DialogWindow) and w.isVisible()]), 1)
        creation.close()
        self.window.edit_point(point_id)
        editor = self.window.edit_dialog
        self.window.add_point_from_double_click(59.94, 30.35)
        with patch("map_app.QDialog.exec_") as coordinates:
            self.window.prompt_coordinates()
        coordinates.assert_not_called()
        self.assertIs(self.window.edit_dialog, editor)
        self.assertTrue(self.window.point_dialog_open)
        editor.close()
        self.assertFalse(self.window.point_dialog_open)
        self.window.add_point_from_double_click(59.94, 30.35)
        self.assertTrue(self.window.dialog_window.isVisible())
        self.window.dialog_window.bridge.cancel()
        self.assertFalse(self.window.point_dialog_open)
        self.assertIsNone(self.window.active_point_dialog)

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
            self.assertEqual(not window.admin_menu.isHidden(), role == "admin")
            window.close()

    def test_account_actions_refresh_role_login_and_return_to_map_after_demotion(self):
        manager = self.window.data_manager
        manager.api.base_url = "https://map.example"
        manager.api.identity = {"id": "u", "login": "before", "role": "admin", "internal": False}
        window = MapApp(manager)
        with patch.object(window.users_tab, "load_users") as load:
            next(action for action in window.admin_menu.actions() if action.text() == "Пользователи").trigger()
            self.assertIs(window.tabs.currentWidget(), window.users_tab)
            load.assert_called_once()
        manager.api.identity.update(login="after", role="worker")
        window.users_tab.identity_changed.emit()
        self.assertEqual(window.workspace_menu_button.text(), "Меню")
        self.assertIn("after", window.workspace_menu_button.toolTip())
        self.assertTrue(window.admin_menu.isHidden())
        self.assertFalse(window.tabs.isTabVisible(1))
        self.assertFalse(window.tabs.isTabVisible(3))
        self.assertEqual(window.tabs.currentIndex(), 0)
        window.map_view.page().runJavaScript.assert_called_with("updateMapSize();")
        window.close()

    def test_logout_without_background_sync_timer_does_not_crash(self):
        self.assertFalse(self.window.sync_timer.isActive())
        self.window.end_session()
        self.assertTrue(self.window.relogin)
        self.assertFalse(self.window.session_close_timer.isActive())

    def test_header_popups_stay_inside_window_and_screen_and_only_one_is_open(self):
        manager = self.window.data_manager
        manager.api.base_url = "https://map.example"
        manager.api.identity = {"id":"root", "login":"internal", "role":"admin", "internal":True}
        window = MapApp(manager)
        window.resize(960, 640)
        screen = self.app.primaryScreen().availableGeometry()
        window.move(screen.right() - 450, screen.top() + 20)
        window.show()
        self.app.processEvents()
        for popup in (window.normal_menu, window.data_menu):
            popup.toggle()
            self.app.processEvents()
            self.assertTrue(popup.isVisible())
            self.assertTrue(popup.available_bounds().contains(popup.geometry()))
            pixel = popup.grab().toImage().pixelColor(4, 30)
            self.assertEqual(pixel.alpha(), 255, "popup background must cover the content beneath it")
            self.assertGreater(pixel.red(), 240)
        self.assertFalse(window.normal_menu.isVisible())
        self.assertTrue(window.data_menu.isVisible())
        window.resize(980, 660)
        self.app.processEvents()
        self.assertFalse(window.data_menu.isVisible())
        window.close()

    def test_navigation_has_direct_admin_actions_keyboard_and_escape(self):
        manager = self.window.data_manager
        manager.api.base_url = "https://map.example"
        manager.api.identity = {"id":"root", "login":"internal", "role":"admin", "internal":True}
        window = MapApp(manager)
        window.show()
        menu = window.normal_menu
        menu.toggle()
        self.app.processEvents()
        buttons = menu.visible_buttons()
        self.assertIn("Пользователи", [button.text() for button in buttons])
        QTest.keyClick(self.app.focusWidget(), Qt.Key_End)
        self.assertEqual(self.app.focusWidget().text(), "Выйти / сменить сервер")
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Escape)
        self.assertFalse(menu.isVisible())
        self.assertIs(self.app.focusWidget(), window.workspace_menu_button)
        menu.toggle()
        with patch.object(window.users_tab, "load_users") as load:
            next(button for button in menu.visible_buttons() if button.text()=="Пользователи").click()
            self.assertIs(window.tabs.currentWidget(), window.users_tab)
            self.assertFalse(menu.isVisible())
            load.assert_called_once()
        window.close()

    def test_export_dialog_selects_legacy_archive(self):
        manager = self.window.data_manager
        path = str(Path(self.temp.name) / "old")
        with patch("map_app.QFileDialog.getSaveFileName", return_value=(path, "Старый формат: data.db и файлы (*.zip *.rar)")), \
             patch.object(manager, "export_archive", return_value={"exported": 2, "files_exported": 1}) as export, \
             patch("map_app.QMessageBox.information"):
            self.window.export_points()
        export.assert_called_once_with(path + ".zip", legacy=True)

    def test_export_dialog_selects_new_gddf_archive_without_extension(self):
        manager = self.window.data_manager
        path = str(Path(self.temp.name) / "new")
        with patch("map_app.QFileDialog.getSaveFileName", return_value=(path, "GDDF: архив с точками и файлами (*.zip *.rar)")), \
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
        with patch("map_app.QFileDialog.getSaveFileName", return_value=(str(Path(path).with_suffix(".gddf")), "Старый формат: data.db и файлы (*.zip *.rar)")), \
             patch.object(manager, "export_archive", return_value={"exported": 2}) as archive, \
             patch("map_app.QMessageBox.information"):
            self.window.export_points()
        archive.assert_called_once_with(path, legacy=True)

    def test_edit_point_updates_coordinates_and_rejects_invalid_wgs84(self):
        point_id = self.window.data_manager.add_point({"name": "Well", "lat": 59.93, "lng": 30.34})
        self.window.points = self.window.data_manager.current_data
        with patch("map_app.QMessageBox.warning") as warning:
            self.window.process_point_edit(point_id, {"name": "Well", "lat": 95.0, "lng": 30.34})
        warning.assert_called_once()
        saved = next(p for p in self.window.data_manager.current_data if p["id"] == point_id)
        self.assertEqual((saved["lat"], saved["lng"]), (59.93, 30.34))

        self.window.process_point_edit(point_id, {"name": "Well moved", "lat": 60.12, "lng": 31.45})
        saved = next(p for p in self.window.data_manager.current_data if p["id"] == point_id)
        self.assertEqual((saved["name"], saved["lat"], saved["lng"]), ("Well moved", 60.12, 31.45))

    def test_point_draft_persists_across_reopen_and_clears_on_save(self):
        self.window.add_point(59.93, 30.34)
        self.window.dialog_window.save_draft({"name": "Draft well", "lat": "59.95", "lng": "30.36"})
        self.window.dialog_window.close()

        self.window.enable_add_point_mode()
        self.window.add_point(59.93, 30.34)
        self.assertEqual(self.window.dialog_window.form_draft["name"], "Draft well")
        self.window.process_point_data(59.95, 30.36, {"name": "Draft well", "lat": 59.95, "lng": 30.36})

        self.window.add_point(59.93, 30.34)
        self.assertIsNone(self.window.dialog_window.form_draft)


if __name__ == "__main__":
    unittest.main()
