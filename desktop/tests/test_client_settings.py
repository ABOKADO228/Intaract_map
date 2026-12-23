import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/my_package"))
from PyQt5.QtWidgets import QApplication, QDialog
from client_settings import load_settings, save_settings, normalize_server_url, server_cache_dir
from config import make_online_basemap
from settings_dialog import SettingsDialog


class ClientSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "client_settings.json"
        self.values = {"server_url": "https://map.example.ru/", "server_token": "server-secret", "carto_key": "map-secret", "remember_keys": False, "api_key": "never-save-ai-key"}

    def test_address_persists_but_keys_require_explicit_opt_in(self):
        save_settings(self.path, self.values)
        loaded = load_settings(self.path)
        self.assertEqual(loaded["server_url"], "https://map.example.ru")
        self.assertEqual(loaded["server_token"], "")
        self.assertEqual(loaded["carto_key"], "")
        self.assertNotIn("secret", self.path.read_text())
        self.values["remember_keys"] = True
        save_settings(self.path, self.values)
        loaded = load_settings(self.path)
        self.assertEqual(loaded["carto_key"], "")
        self.assertNotIn("carto_key", self.path.read_text())
        self.assertEqual(loaded["server_token"], "server-secret")
        self.assertNotIn("api_key", self.path.read_text())
        self.values["remember_keys"] = False
        save_settings(self.path, self.values)
        self.assertNotIn("secret", self.path.read_text())

    def test_bad_address_is_not_saved_and_failed_write_preserves_previous_settings(self):
        save_settings(self.path, self.values)
        before = self.path.read_bytes()
        for url in ("file:///db", "https://user:password@map.example", "http://map.example:bad", "https://map.example/?key=x"):
            with self.assertRaises(ValueError):
                normalize_server_url(url)
        with patch("client_settings.os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                save_settings(self.path, {**self.values, "server_url": "https://other.example"})
        self.assertEqual(self.path.read_bytes(), before)

    def test_remote_server_has_separate_cache_and_rotating_map_key_changes_only_url(self):
        self.assertEqual(server_cache_dir(self.temp.name, "http://127.0.0.1:8080"), Path(self.temp.name))
        self.assertNotEqual(server_cache_dir(self.temp.name, "https://a.example"), server_cache_dir(self.temp.name, "https://b.example"))
        base = make_online_basemap("test+key&value")
        self.assertEqual(parse_qs(urlsplit(base["url"]).query), {"key": ["test+key&value"]})
        self.assertIn("CARTO", base["options"]["attribution"])
        self.assertEqual(make_online_basemap("")["name"], "OpenStreetMap")

    def test_settings_dialog_has_no_map_key_field_and_saves_connection(self):
        dialog = SettingsDialog(self.values, path=self.path)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(hasattr(dialog, "carto_key"))
        dialog.save()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertEqual(dialog.settings["server_token"], "server-secret")
        self.assertNotIn("carto_key", json.loads(self.path.read_text()))

    def test_settings_dialog_does_not_accept_invalid_address(self):
        dialog = SettingsDialog(self.values, path=self.path)
        self.addCleanup(dialog.deleteLater)
        dialog.server_url.setText("not a url")
        dialog.save()
        self.assertNotEqual(dialog.result(), QDialog.Accepted)
        self.assertFalse(self.path.exists())

    def test_settings_dialog_requires_password_before_checking_or_saving(self):
        dialog = SettingsDialog(self.values, path=self.path)
        self.addCleanup(dialog.deleteLater)
        dialog.server_token.clear()
        dialog.check_connection()
        self.assertIsNone(dialog.worker)
        self.assertIn("Введите пароль сервера", dialog.status.text())
        dialog.save()
        self.assertNotEqual(dialog.result(), QDialog.Accepted)
        self.assertFalse(self.path.exists())
