from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests
import base64

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/my_package"))
from api_client import ApiClient, ApiError
from data_manager import DataManager


class ApiClientTest(unittest.TestCase):
    def test_login_exchanges_credentials_for_session_and_expiry_is_distinct_from_network_error(self):
        response = Mock(ok=True, status_code=200)
        response.json.return_value = {"token": "session.example", "user": {"id": "u", "role": "worker"}}
        api = ApiClient("https://map.example", token="")
        with patch("api_client.requests.request", return_value=response) as request:
            api.login("user", "worker", "user password")
            self.assertEqual(request.call_args.kwargs["json"], {"mode": "user", "login": "worker", "password": "user password"})
            api.list_points()
            self.assertEqual(request.call_args.kwargs["headers"]["Authorization"], "Bearer session.example")
        with patch("api_client.requests.request", side_effect=requests.ConnectionError):
            with self.assertRaises(ApiError):
                api.list_points()
        self.assertFalse(api.auth_failed)
        with patch("api_client.requests.request", return_value=Mock(status_code=401)):
            with self.assertRaisesRegex(ApiError, "Сеанс завершён"):
                api.list_points()
        self.assertTrue(api.auth_failed)

    def test_successful_http_response_with_invalid_json_is_an_explicit_api_error(self):
        response = Mock(ok=True,status_code=200)
        response.json.side_effect = ValueError('bad JSON')
        with patch('api_client.requests.request',return_value=response):
            with self.assertRaisesRegex(ApiError,'некорректный ответ'):
                ApiClient('http://localhost:8080',token='test').list_points()
    def test_connection_failure_is_explicit_without_local_database(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("api_client.requests.request", side_effect=requests.ConnectionError):
                with self.assertRaises(ApiError):
                    DataManager(directory, api=ApiClient("http://127.0.0.1:1"))
            self.assertEqual(list(Path(directory).rglob("*.db")), [])

    def test_failed_write_does_not_change_loaded_points(self):
        api = Mock()
        api.list_points.return_value = []
        api.create_point.side_effect = ApiError("Unavailable")
        with tempfile.TemporaryDirectory() as directory:
            manager = DataManager(directory, api=api)
            with self.assertRaises(ApiError):
                manager.add_point({"name": "Well", "lat": 1, "lng": 2})
            self.assertEqual(manager.current_data, [])

    def test_request_sends_bearer_and_encodes_attachment_name(self):
        response = Mock(ok=True, status_code=200, content=b"attachment")
        with patch("api_client.requests.request", return_value=response) as request:
            self.assertEqual(ApiClient("http://localhost:8080", token="test").download_file("file name.txt"), b"attachment")
        self.assertEqual(request.call_args.args, ("GET", "http://localhost:8080/files/file%20name.txt"))
        self.assertEqual(request.call_args.kwargs["headers"], {"Authorization": "Basic bWFwOnRlc3Q="})

    def test_password_is_required_and_unicode_is_encoded_without_redirects(self):
        with patch("api_client.requests.request") as request:
            with self.assertRaisesRegex(ApiError, "пароль сервера"):
                ApiClient("http://localhost:8080", token=" ").list_points()
            request.assert_not_called()
        response = Mock(ok=True, status_code=200)
        response.json.return_value = []
        with patch("api_client.requests.request", return_value=response) as request:
            ApiClient("https://map.example", token="пароль: с пробелами 🔑").list_points()
        encoded = request.call_args.kwargs["headers"]["Authorization"].split(" ", 1)[1]
        self.assertEqual(base64.b64decode(encoded).decode("utf-8"), "map:пароль: с пробелами 🔑")
        self.assertFalse(request.call_args.kwargs["allow_redirects"])

    def test_incorrect_password_has_clear_error(self):
        with patch("api_client.requests.request", return_value=Mock(status_code=401)):
            with self.assertRaisesRegex(ApiError, "Неверный пароль сервера"):
                ApiClient("http://localhost:8080", token="wrong").list_points()

    def test_incorrect_employee_login_does_not_blame_server_password(self):
        with patch("api_client.requests.request", return_value=Mock(status_code=401)):
            with self.assertRaisesRegex(ApiError, "Неверный логин или пароль пользователя"):
                ApiClient("https://map.example").login("user", "employee", "wrong")
