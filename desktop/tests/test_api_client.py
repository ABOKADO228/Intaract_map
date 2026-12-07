from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/my_package"))
from api_client import ApiClient, ApiError
from data_manager import DataManager


class ApiClientTest(unittest.TestCase):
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
        self.assertEqual(request.call_args.kwargs["headers"], {"Authorization": "Bearer test"})
