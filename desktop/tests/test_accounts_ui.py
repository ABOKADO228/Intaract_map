import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/my_package"))
from PyQt5.QtCore import QElapsedTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QLabel, QMessageBox
from accounts_ui import LoginDialog, UsersTab, ServerSettingsTab, ProfileTab
from api_client import ApiClient, ApiError
import requests


class AccountsUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, widget):
        timer = QElapsedTimer()
        timer.start()
        while widget.worker is not None and timer.elapsed() < 5000:
            QTest.qWait(10)
        self.assertIsNone(widget.worker)

    def account_api(self):
        api = ApiClient("https://map.example", token="session.test")
        api.identity = {"id": "root", "login": "internal", "role": "admin", "internal": True}
        return api

    def test_missing_preview_api_reports_error_without_unhandled_qt_exception(self):
        panel = UsersTab(object())
        self.addCleanup(panel.deleteLater)
        with patch("sys.excepthook") as unhandled:
            panel.load_users()
            self.wait(panel)
        unhandled.assert_not_called()
        self.assertIn("request", panel.status.text())
        self.assertTrue(panel.isEnabled())

    def test_users_load_empty_list_and_recover_after_network_or_payload_error(self):
        api = self.account_api()
        panel = UsersTab(api)
        self.addCleanup(panel.deleteLater)
        for reply, message in [(ApiError("Нет соединения"), "Нет соединения"), ({"invalid": []}, "некорректный")]:
            def request(method, path, **kwargs):
                if path == "/auth/me": return api.identity
                if isinstance(reply, Exception): raise reply
                return reply
            with patch.object(api, "request", side_effect=request), patch("sys.excepthook") as unhandled:
                panel.load_users(); self.wait(panel)
            unhandled.assert_not_called()
            self.assertIn(message, panel.status.text())
            self.assertTrue(panel.isEnabled())
        with patch.object(api, "request", side_effect=lambda method, path, **kw: api.identity if path == "/auth/me" else []):
            panel.load_users(); self.wait(panel)
        self.assertEqual(panel.users, [])
        self.assertIn("Пока нет пользователей", panel.rows_layout.itemAt(0).widget().text())

    def test_create_role_change_and_delete_refresh_actual_user_data(self):
        api = self.account_api()
        panel = UsersTab(api)
        self.addCleanup(panel.deleteLater)
        users = {}
        def request(method, path, payload=None):
            if path == "/auth/me": return dict(api.identity)
            if method == "POST":
                users["u1"] = {"id": "u1", "login": payload["login"], "role": payload["role"]}
            elif method == "PUT": users["u1"].update(payload)
            elif method == "DELETE": users.pop("u1")
            return [dict(user) for user in users.values()] if method == "GET" else {}
        panel.create_user()
        editor = panel.user_editor
        editor.login.setText("<b>employee</b>"); editor.password.setText("test-only password")
        with patch.object(api, "request", side_effect=request):
            editor.submit(); self.wait(panel)
            self.assertIsNone(panel.user_editor)
            label = panel.rows_layout.itemAt(0).widget().findChild(QLabel, "userName")
            self.assertEqual(label.textFormat(), 0)  # Qt.PlainText
            panel.set_role("u1", "admin"); self.wait(panel)
            self.assertEqual(panel.users[0]["role"], "admin", "edit actions must see the updated role")
            with patch("accounts_ui.QMessageBox.question", return_value=QMessageBox.No):
                panel.delete_user(panel.users[0])
                self.assertIn("u1", users)
            with patch("accounts_ui.QMessageBox.question", return_value=QMessageBox.Yes):
                panel.delete_user(panel.users[0]); self.wait(panel)
            self.assertFalse(users)

    def test_user_search_and_role_filter_apply_together_without_network_requests(self):
        panel = UsersTab(self.account_api())
        self.addCleanup(panel.deleteLater)
        panel.show_users([{"id":"1", "login":"Ivan", "role":"worker"},
                          {"id":"2", "login":"ivan.admin", "role":"admin"},
                          {"id":"3", "login":"other", "role":"admin"}])
        panel.query.setText("IVAN")
        self.assertEqual(panel.rows_layout.count(), 2)
        panel.role_filter.setCurrentIndex(2)
        self.assertEqual(panel.rows_layout.count(), 1)
        self.assertEqual(panel.rows_layout.itemAt(0).widget().findChild(QLabel,"userName").name, "ivan.admin")
        panel.query.setText("missing")
        self.assertIn("не найдены", panel.rows_layout.itemAt(0).widget().text())

    def test_user_editor_is_single_and_failed_save_preserves_the_original_account(self):
        api = self.account_api()
        panel = UsersTab(api)
        self.addCleanup(panel.deleteLater)
        user = {"id":"1", "login":"before", "role":"worker"}
        panel.edit_user(user)
        editor = panel.user_editor
        editor.login.setText("draft")
        panel.create_user()
        panel.edit_user({"id":"2", "login":"other", "role":"admin"})
        self.assertIs(panel.user_editor, editor)
        self.assertEqual(editor.login.text(), "draft")
        with patch.object(api,"request",side_effect=ApiError("Нет соединения")) as request:
            editor.submit(); self.wait(panel)
        self.assertEqual(request.call_args.args[1], "/auth/users/1")
        self.assertIs(panel.user_editor, editor)
        self.assertEqual(editor.login.text(), "draft")
        self.assertIn("Нет соединения", editor.status.text())
        editor.reject()
        self.assertIsNone(panel.user_editor)

    def test_failed_role_update_rolls_back_display_and_self_demotion_refreshes_identity(self):
        api = self.account_api()
        panel = UsersTab(api)
        self.addCleanup(panel.deleteLater)
        user = {"id": "root", "login": "admin", "role": "admin"}
        panel.show_users([user])
        with patch.object(api, "request", side_effect=ApiError("Не сохранено")):
            panel.set_role("root", "worker"); self.wait(panel)
        self.assertEqual(panel.users, [user])
        self.assertIn("Не сохранено", panel.status.text())
        worker = {**api.identity, "role": "worker", "internal": False}
        with patch.object(api, "request", side_effect=lambda method, path, **kw: worker if path == "/auth/me" else {} ) as request:
            panel.set_role("root", "worker"); self.wait(panel)
        self.assertEqual(api.identity["role"], "worker")
        self.assertFalse(any(call.args[1] == "/auth/users" for call in request.call_args_list))

    def test_profile_save_updates_identity_and_normalized_login_and_clears_passwords(self):
        api = self.account_api()
        api.identity.update(login="before", internal=False)
        panel = ProfileTab(api)
        self.addCleanup(panel.deleteLater)
        panel.login.setText("Renamed"); panel.current.setText("test old"); panel.new.setText("test new")
        changed = {**api.identity, "login": "renamed"}
        with patch.object(api, "request", return_value=changed):
            panel.save_profile(); self.wait(panel)
        self.assertEqual(api.identity["login"], "renamed")
        self.assertEqual(panel.login.text(), "renamed")
        self.assertEqual((panel.current.text(), panel.new.text()), ("", ""))

    def test_remembered_session_can_resume_offline_but_401_never_uses_cached_identity(self):
        settings = {"server_url": "https://map.example", "server_token": "session.saved", "remember_keys": True,
                    "user": {"id": "u", "role": "worker", "login": "employee", "internal": False}}
        offline = LoginDialog(settings)
        self.addCleanup(offline.deleteLater)
        with patch("api_client.requests.request", side_effect=requests.ConnectionError):
            offline.resume_session()
            self.wait(offline)
        self.assertEqual(offline.result(), QDialog.Accepted)
        revoked = LoginDialog(settings)
        self.addCleanup(revoked.deleteLater)
        with patch("api_client.requests.request", return_value=Mock(status_code=401)):
            revoked.resume_session()
            self.wait(revoked)
        self.assertNotEqual(revoked.result(), QDialog.Accepted)
        self.assertIsNone(revoked.api)

    def test_login_saves_session_without_saving_password_and_failure_keeps_login_open(self):
        dialog = LoginDialog({"server_url": "https://map.example", "carto_key": ""})
        self.addCleanup(dialog.deleteLater)
        dialog.login.setText("employee")
        dialog.password.setText("private password")
        response = Mock(ok=True, status_code=200)
        response.json.return_value = {"token": "session.proof", "user": {"role": "worker", "login": "employee", "internal": False}}
        with patch("api_client.requests.request", return_value=Mock(status_code=401)), patch("accounts_ui.save_settings") as save:
            dialog.sign_in()
            self.wait(dialog)
            save.assert_not_called()
            self.assertNotEqual(dialog.result(), QDialog.Accepted)
        with patch("api_client.requests.request", return_value=response), patch("accounts_ui.save_settings") as save:
            dialog.sign_in()
            self.wait(dialog)
            self.assertEqual(dialog.result(), QDialog.Accepted)
            self.assertEqual(dialog.api.token, "session.proof")
            self.assertNotIn("private password", str(save.call_args))
        self.assertEqual(dialog.password.text(), "")

    def test_password_change_control_is_exclusive_to_internal_and_clears_after_success(self):
        api = ApiClient("https://map.example", token="session.root")
        api.identity = {"role": "admin", "internal": False}
        admin = UsersTab(api)
        self.addCleanup(admin.deleteLater)
        self.assertFalse(hasattr(admin, "current"))
        api.identity = {"role": "admin", "internal": True}
        internal_users = UsersTab(api)
        self.addCleanup(internal_users.deleteLater)
        self.assertFalse(hasattr(internal_users, "current"))
        internal = ServerSettingsTab(api)
        self.addCleanup(internal.deleteLater)
        internal.current.setText("old")
        internal.new.setText("new")
        with patch.object(api, "request", return_value={"ok": True}) as request:
            internal.change_password()
            self.wait(internal)
        request.assert_called_once_with("PUT", "/auth/server-password", payload={"current_password": "old", "new_password": "new"})
        self.assertTrue(api.auth_failed)
        self.assertEqual(internal.current.text(), "")
        self.assertEqual(internal.new.text(), "")
