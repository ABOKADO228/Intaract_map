import base64
import hashlib
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = PROJECT_ROOT / "src" / "my_package"
sys.path.insert(0, str(PACKAGE_ROOT))

from tile_manager import TileManager  # noqa: E402
from api_fixture import MemoryApi  # noqa: E402


class TileManagerOfflineTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = PROJECT_ROOT / "tests" / "_tmp" / self._testMethodName
        if self.temp_dir.exists():
            self._remove_tree(self.temp_dir)
        self.temp_dir.mkdir(parents=True)

    def tearDown(self):
        self._remove_tree(self.temp_dir)
        temp_root = PROJECT_ROOT / "tests" / "_tmp"
        if temp_root.exists() and not any(temp_root.iterdir()):
            temp_root.rmdir()

    @staticmethod
    def _remove_tree(path: Path):
        if not path.exists():
            return

        root = (PROJECT_ROOT / "tests" / "_tmp").resolve()
        target = path.resolve()
        if root != target and root not in target.parents:
            raise RuntimeError(f"Refusing to remove outside test temp dir: {target}")

        for child in sorted(target.rglob("*"), reverse=True):
            if child.is_file():
                child.unlink()
            else:
                child.rmdir()
        target.rmdir()

    def test_cached_tile_returns_data_url_without_network(self):
        manager = TileManager(self.temp_dir, api=MemoryApi())
        url = manager.get_tile_url(1, 1, 1)
        tile_bytes = b"fake png bytes"
        filename = hashlib.md5(url.encode()).hexdigest() + ".png"
        tile_path = self.temp_dir / "tiles" / filename
        tile_path.write_bytes(tile_bytes)

        manager.api.upload_tile(url, tile_bytes, manager.get_current_timestamp())

        self.assertTrue(manager.is_tile_cached(url))
        self.assertEqual(manager.get_tile(url), tile_bytes)

        data_url = manager.get_tile_data_url(url)
        self.assertEqual(
            data_url,
            "data:image/png;base64," + base64.b64encode(tile_bytes).decode("utf-8"),
        )

        stats = manager.get_stats()
        self.assertEqual(stats["total_tiles"], 1)

    def test_download_without_key_does_not_request_watermarked_tiles(self):
        manager = TileManager(self.temp_dir, api=MemoryApi())
        manager.api_key = ""
        with patch("tile_manager.requests.get") as get:
            self.assertFalse(manager.download_tile(manager.get_tile_url(1, 1, 1)))
        get.assert_not_called()

    def test_download_authenticates_without_changing_cache_identity(self):
        manager = TileManager(self.temp_dir, api=MemoryApi())
        manager.api_key = "test-key"
        url = manager.get_tile_url(1, 1, 1)
        self.assertEqual(url, "https://c.basemaps.cartocdn.com/rastertiles/voyager/1/1/1.png")
        response = Mock(status_code=200, content=b"test tile")
        with patch("tile_manager.requests.get", return_value=response) as get:
            self.assertTrue(manager.download_tile(url))
        get.assert_called_once_with(url, params={"key": "test-key"}, timeout=10)
        self.assertEqual(manager.get_tile(url), b"test tile")


if __name__ == "__main__":
    unittest.main()
