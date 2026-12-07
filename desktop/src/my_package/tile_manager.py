"""Server-owned tile metadata and blobs, with a disposable local file cache."""
import base64
import hashlib
import math
from pathlib import Path
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from api_client import ApiClient, ApiError
from config import CARTO_API_KEY


class TileManager:
    def __init__(self, data_dir, api=None):
        self.api = api or ApiClient()
        self.api_key = CARTO_API_KEY
        self.data_dir = Path(data_dir)
        self.tiles_dir = self.data_dir / "tiles"
        self.tiles_dir.mkdir(parents=True, exist_ok=True)
        self._tile_cache = {}
        self._cache_lock = threading.Lock()
        self._max_memory_cache = 1000
        self.load_offline_tilesets()

    def load_offline_tilesets(self):
        self.offline_tilesets = self.api.list_tilesets()

    def get_current_timestamp(self):
        return time.strftime('%Y-%m-%d %H:%M:%S')

    def get_tile_url(self, zoom, x, y):
        subdomain = 'abcd'[(x + y) % 4]
        return f'https://{subdomain}.basemaps.cartocdn.com/rastertiles/voyager/{zoom}/{x}/{y}.png'

    def _tile_path(self, url):
        return self.tiles_dir / (hashlib.md5(url.encode()).hexdigest() + '.png')

    def download_tile(self, url):
        if not self.api_key:
            return False
        try:
            response = requests.get(url, params={"key": self.api_key}, timeout=10)
        except requests.RequestException as exc:
            raise ApiError("CARTO недоступен") from exc
        if response.status_code != 200:
            raise ApiError(f"CARTO: HTTP {response.status_code}")
        self.api.upload_tile(url, response.content, self.get_current_timestamp())
        self._tile_path(url).write_bytes(response.content)
        return True

    def download_tile_batch(self, urls):
        cached = self._get_cached_urls(urls)
        remaining = [url for url in urls if url not in cached]
        with ThreadPoolExecutor(max_workers=5) as executor:
            return len(cached) + sum(executor.map(self.download_tile, remaining))

    def get_tile(self, url):
        with self._cache_lock:
            data = self._tile_cache.get(url)
        if data is not None:
            return data
        path = self._tile_path(url)
        if path.is_file():
            data = path.read_bytes()
        else:
            data = self.api.download_tile(url)
            if data is None:
                return None
            path.write_bytes(data)
        with self._cache_lock:
            if len(self._tile_cache) < self._max_memory_cache:
                self._tile_cache[url] = data
        return data

    def get_tile_data_url(self, url):
        data = self.get_tile(url)
        return 'data:image/png;base64,' + base64.b64encode(data).decode('ascii') if data else ''

    def is_tile_cached(self, url):
        return bool(self._get_cached_urls([url]))

    def _get_cached_urls(self, urls):
        return self.api.cached_tiles(list(urls)) if urls else set()

    def download_area(self, bounds, zoom_levels, name, progress_callback=None, thread=None):
        """Скачивает тайлы CartoDB Voyager для указанной области"""
        min_lat, min_lon, max_lat, max_lon = bounds
        tiles_downloaded = 0

        all_urls = []
        for zoom in zoom_levels:
            min_tile_x = self.lon_to_tile_x(min_lon, zoom)
            max_tile_x = self.lon_to_tile_x(max_lon, zoom)
            min_tile_y = self.lat_to_tile_y(max_lat, zoom)
            max_tile_y = self.lat_to_tile_y(min_lat, zoom)

            print(f"Zoom {zoom}: tiles from ({min_tile_x}, {min_tile_y}) to ({max_tile_x}, {max_tile_y})")

            for x in range(min_tile_x, max_tile_x + 1):
                for y in range(min_tile_y, max_tile_y + 1):
                    url = self.get_tile_url(zoom, x, y)
                    all_urls.append(url)

        total_tiles = len(all_urls)
        print(f"Всего тайлов CartoDB Voyager для загрузки: {total_tiles}")

        batch_size = 50
        for i in range(0, len(all_urls), batch_size):
            if thread and not thread._is_running:
                print("Загрузка прервана пользователем")
                return tiles_downloaded

            batch_urls = all_urls[i:i + batch_size]
            downloaded_in_batch = self.download_tile_batch(batch_urls)
            tiles_downloaded += downloaded_in_batch

            if progress_callback:
                progress_callback.emit(i + len(batch_urls), total_tiles)

        if tiles_downloaded > 0:
            self.api.store_tileset(name, list(bounds), min(zoom_levels), max(zoom_levels), self.get_current_timestamp())
            self.load_offline_tilesets()

        return tiles_downloaded

    def download_visible_area(self, bounds, zoom_levels, name, progress_callback=None, thread=None):
        """Скачивает тайлы только для видимой области на выбранных zoom уровнях"""
        return self.download_area(bounds, zoom_levels, name, progress_callback, thread)

    def estimate_download_size(self, bounds, zoom_levels):
        """Оценивает размер загрузки в МБ для CartoDB Voyager"""
        total_tiles = 0
        for zoom in zoom_levels:
            min_tile_x = self.lon_to_tile_x(bounds[1], zoom)
            max_tile_x = self.lon_to_tile_x(bounds[3], zoom)
            min_tile_y = self.lat_to_tile_y(bounds[2], zoom)
            max_tile_y = self.lat_to_tile_y(bounds[0], zoom)

            total_tiles += (max_tile_x - min_tile_x + 1) * (max_tile_y - min_tile_y + 1)

        estimated_size_mb = (total_tiles * 20) / 1024
        return round(estimated_size_mb, 1)

    def estimate_visible_area_size(self, bounds, zoom):
        """Оценивает размер загрузки для видимой области (для обратной совместимости)"""
        return self.estimate_download_size(bounds, [zoom])

    @staticmethod
    def lon_to_tile_x(lon, zoom):
        return int((lon + 180.0) / 360.0 * (2 ** zoom))

    @staticmethod
    def lat_to_tile_y(lat, zoom):
        lat_rad = math.radians(lat)
        return int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * (2 ** zoom))

    def get_stats(self):
        stats = self.api.tile_stats()
        stats['memory_cached'] = len(self._tile_cache)
        self.offline_tilesets = stats['tilesets']
        return stats

    def clear_cache(self):
        self.api.clear_tiles()
        with self._cache_lock:
            self._tile_cache.clear()
        for path in self.tiles_dir.glob('*.png'):
            path.unlink()
        self.offline_tilesets = {}
        return True

    def _generate_urls_for_area(self, bounds, zoom_levels):
        min_lat, min_lon, max_lat, max_lon = bounds
        urls = []

        for zoom in zoom_levels:
            min_tile_x = self.lon_to_tile_x(min_lon, zoom)
            max_tile_x = self.lon_to_tile_x(max_lon, zoom)
            min_tile_y = self.lat_to_tile_y(max_lat, zoom)
            max_tile_y = self.lat_to_tile_y(min_lat, zoom)

            for x in range(min_tile_x, max_tile_x + 1):
                for y in range(min_tile_y, max_tile_y + 1):
                    urls.append(self.get_tile_url(zoom, x, y))

        return urls

    def remove_tileset(self, name):
        self.load_offline_tilesets()
        if name not in self.offline_tilesets:
            return None
        tileset = self.offline_tilesets[name]
        urls = self._generate_urls_for_area(tileset['bounds'], range(tileset['min_zoom'], tileset['max_zoom'] + 1))
        removed = self.api.remove_tileset(name, urls)
        local_removed = 0
        for url in urls:
            with self._cache_lock:
                self._tile_cache.pop(url, None)
            path = self._tile_path(url)
            if path.is_file():
                path.unlink()
                local_removed += 1
        self.load_offline_tilesets()
        return removed, local_removed
