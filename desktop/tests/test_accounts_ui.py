import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/my_package"))
from PyQt5.QtCore import QElapsedTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog
from accounts_ui import LoginDialog, UsersTab, ServerSettingsTab
from api_client import ApiClient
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
