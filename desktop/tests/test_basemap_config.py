import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


CONFIG = Path(__file__).resolve().parents[1] / "src" / "my_package" / "config.py"


class BasemapConfigTest(unittest.TestCase):
    def test_without_key_uses_osm_online(self):
        with patch.dict(os.environ, {"CARTO_API_KEY": ""}):
            config = runpy.run_path(str(CONFIG))
        online = config["ONLINE_BASEMAP"]
        self.assertEqual(online["name"], "OpenStreetMap")
        self.assertEqual(online["url"], "https://tile.openstreetmap.org/{z}/{x}/{y}.png")
        self.assertIn("openstreetmap.org/copyright", online["options"]["attribution"])

    def test_carto_key_is_encoded_in_online_url(self):
        with patch.dict(os.environ, {"CARTO_API_KEY": "test+key&value"}):
            config = runpy.run_path(str(CONFIG))
        online = config["ONLINE_BASEMAP"]
        self.assertEqual(online["name"], "CartoDB Voyager")
        url = urlsplit(online["url"])
        self.assertEqual(url.hostname, "basemaps.cartocdn.com")
        self.assertEqual(parse_qs(url.query), {"key": ["test+key&value"]})


if __name__ == "__main__":
    unittest.main()
