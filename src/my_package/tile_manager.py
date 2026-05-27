import sqlite3
import requests
from pathlib import Path
import hashlib
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading


class TileManager:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.tiles_dir = self.data_dir / "tiles"
        self.tiles_db = self.data_dir / "tiles.db"
        self.tiles_dir.mkdir(parents=True, exist_ok=True)

        # CartoDB Voyager конфигурация
        self.tile_source = {
            'url_template': 'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png',
            'subdomains': ['a', 'b', 'c', 'd'],
            'attribution': '© OpenStreetMap © CARTO'
        }

        # Кэш для быстрого доступа
        self._tile_cache = {}
        self._cache_lock = threading.Lock()
        self._popular_tiles = set()
        self._max_memory_cache = 1000
        self._has_access_columns = False

        self.init_database()
        self.load_offline_tilesets()
        self.preload_popular_tiles()

    def _connect(self):
        conn = sqlite3.connect(self.tiles_db)
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def init_database(self):
        """Инициализирует базу данных для хранения информации о тайлах"""
        conn = self._connect()
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS tiles (
                url TEXT PRIMARY KEY,
                filename TEXT,
                added_date TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS tilesets (
                name TEXT PRIMARY KEY,
                bounds TEXT,
                min_zoom INTEGER,
                max_zoom INTEGER,
                created_date TEXT
            )
        ''')

        # Проверяем и добавляем отсутствующие столбцы
        cursor.execute("PRAGMA table_info(tiles)")
        columns = [column[1] for column in cursor.fetchall()]

        if 'access_count' not in columns:
            try:
                cursor.execute('ALTER TABLE tiles ADD COLUMN access_count INTEGER DEFAULT 0')
                print("Добавлен столбец access_count в таблицу tiles")
            except sqlite3.OperationalError as e:
                print(f"Ошибка добавления столбца access_count: {e}")

        if 'last_access' not in columns:
            try:
                cursor.execute('ALTER TABLE tiles ADD COLUMN last_access TEXT')
                print("Добавлен столбец last_access в таблицу tiles")
            except sqlite3.OperationalError as e:
                print(f"Ошибка добавления столбца last_access: {e}")

        cursor.execute("PRAGMA table_info(tiles)")
        columns = [column[1] for column in cursor.fetchall()]
        self._has_access_columns = 'access_count' in columns and 'last_access' in columns

        try:
            cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_tiles_access_count 
                ON tiles(access_count DESC)
            ''')
        except sqlite3.OperationalError as e:
            print(f"Ошибка создания индекса: {e}")

        conn.commit()
        conn.close()

    def load_offline_tilesets(self):
        """Загружает информацию о доступных офлайн тайлсетах"""
        self.offline_tilesets = {}
        conn = self._connect()
        cursor = conn.cursor()

        try:
            cursor.execute("SELECT name, bounds, min_zoom, max_zoom FROM tilesets")
            for row in cursor.fetchall():
                name, bounds, min_zoom, max_zoom = row
                self.offline_tilesets[name] = {
                    'bounds': json.loads(bounds),
                    'min_zoom': min_zoom,
                    'max_zoom': max_zoom
                }
        except sqlite3.OperationalError as e:
            print(f"Ошибка загрузки tilesets: {e}")
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS tilesets (
                    name TEXT PRIMARY KEY,
                    bounds TEXT,
                    min_zoom INTEGER,
                    max_zoom INTEGER,
                    created_date TEXT
                )
            ''')
            conn.commit()

        conn.close()

    def preload_popular_tiles(self):
        """Предзагружает популярные тайлы в память"""
        if not self._has_access_columns:
            return

        try:
            conn = self._connect()
            cursor = conn.cursor()

            cursor.execute('''
                SELECT url, filename FROM tiles
                WHERE access_count > 0
                ORDER BY access_count DESC
                LIMIT ?
            ''', (self._max_memory_cache // 2,))

            for url, filename in cursor.fetchall():
                filepath = self.tiles_dir / filename
                if filepath.exists():
                    try:
                        with open(filepath, 'rb') as f:
                            with self._cache_lock:
                                self._tile_cache[url] = f.read()
                                self._popular_tiles.add(url)
                    except Exception as e:
                        print(f"Ошибка предзагрузки тайла {filename}: {e}")

            conn.close()
            print(f"Предзагружено {len(self._tile_cache)} популярных тайлов в память")
        except Exception as e:
            print(f"Ошибка предзагрузки тайлов: {e}")

    def get_current_timestamp(self):
        """Возвращает текущую временную метку в строковом формате"""
        return time.strftime('%Y-%m-%d %H:%M:%S')

    def update_access_count(self, url):
        """Обновляет счетчик обращений к тайлу"""
        if not self._has_access_columns:
            return

        try:
            conn = self._connect()
            cursor = conn.cursor()

            cursor.execute('''
                UPDATE tiles
                SET access_count = access_count + 1, last_access = ?
                WHERE url = ?
            ''', (self.get_current_timestamp(), url))

            conn.commit()
            conn.close()
        except Exception as e:
            print(f"Ошибка обновления счетчика доступа: {e}")

    def get_tile_url(self, zoom, x, y):
        """Генерирует URL для тайла CartoDB Voyager"""
        subdomain = self.tile_source['subdomains'][(x + y) % len(self.tile_source['subdomains'])]
        url = self.tile_source['url_template'].format(
            s=subdomain,
            z=zoom,
            x=x,
            y=y,
            r=''
        )
        return url

    def download_tile(self, url):
        """Скачивает и сохраняет тайл"""
        try:
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                filename = hashlib.md5(url.encode()).hexdigest() + ".png"
                filepath = self.tiles_dir / filename

                with open(filepath, 'wb') as f:
                    f.write(response.content)

                conn = self._connect()
                cursor = conn.cursor()

                if self._has_access_columns:
                    cursor.execute(
                        "INSERT OR REPLACE INTO tiles (url, filename, added_date, access_count, last_access) VALUES (?, ?, ?, 0, ?)",
                        (url, filename, self.get_current_timestamp(), self.get_current_timestamp())
                    )
                else:
                    cursor.execute(
                        "INSERT OR REPLACE INTO tiles (url, filename, added_date) VALUES (?, ?, ?)",
                        (url, filename, self.get_current_timestamp())
                    )

                conn.commit()
                conn.close()

                return True
        except Exception as e:
            print(f"Ошибка загрузки тайла {url}: {e}")

        return False

    def download_tile_batch(self, urls):
        """Скачивает несколько тайлов параллельно"""
        # Один запрос к SQLite на батч вместо отдельной проверки для каждого URL.
        cached_urls = self._get_cached_urls(urls)
        urls_to_download = [url for url in urls if url not in cached_urls]

        def download_single(url):
            try:
                return self.download_tile(url), url
            except Exception as e:
                print(f"Ошибка при пакетной загрузке {url}: {e}")
                return False, url

        successful = len(cached_urls)
        if not urls_to_download:
            return successful

        with ThreadPoolExecutor(max_workers=5) as executor:
            future_to_url = {executor.submit(download_single, url): url for url in urls_to_download}
            for future in as_completed(future_to_url):
                result, url = future.result()
                if result:
                    successful += 1

        return successful

    def get_tile(self, url):
        """Получает тайл из кэша или возвращает None"""
        with self._cache_lock:
            if url in self._tile_cache:
                return self._tile_cache[url]

        conn = self._connect()
        cursor = conn.cursor()

        cursor.execute("SELECT filename FROM tiles WHERE url = ?", (url,))
        result = cursor.fetchone()
        conn.close()

        if result:
            filename = result[0]
            filepath = self.tiles_dir / filename
            if filepath.exists():
                try:
                    with open(filepath, 'rb') as f:
                        tile_data = f.read()

                        self.update_access_count(url)

                        with self._cache_lock:
                            if len(self._tile_cache) < self._max_memory_cache:
                                self._tile_cache[url] = tile_data

                        return tile_data
                except Exception as e:
                    print(f"Ошибка чтения файла тайла {filepath}: {e}")

        return None

    def get_tile_data_url(self, url):
        """Возвращает Data URL для тайла"""
        try:
            tile_data = self.get_tile(url)
            if tile_data:
                import base64
                base64_data = base64.b64encode(tile_data).decode('utf-8')
                return f"data:image/png;base64,{base64_data}"
        except Exception as e:
            print(f"Ошибка создания Data URL для {url}: {e}")

        return ""

    def is_tile_cached(self, url):
        """Проверяет, есть ли тайл в кэше"""
        return bool(self._get_cached_urls([url]))

    def _get_cached_urls(self, urls):
        """Пакетно проверяет наличие тайлов в памяти или SQLite."""
        if not urls:
            return set()

        with self._cache_lock:
            cached_urls = {url for url in urls if url in self._tile_cache}

        remaining_urls = [url for url in urls if url not in cached_urls]
        if not remaining_urls:
            return cached_urls

        conn = self._connect()
        cursor = conn.cursor()

        for offset in range(0, len(remaining_urls), 900):
            chunk = remaining_urls[offset:offset + 900]
            placeholders = ",".join("?" for _ in chunk)
            cursor.execute(f"SELECT url FROM tiles WHERE url IN ({placeholders})", chunk)
            cached_urls.update(row[0] for row in cursor.fetchall())

        conn.close()
        return cached_urls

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
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute(
                "INSERT OR REPLACE INTO tilesets (name, bounds, min_zoom, max_zoom, created_date) VALUES (?, ?, ?, ?, ?)",
                (name, json.dumps(bounds), min(zoom_levels), max(zoom_levels), self.get_current_timestamp())
            )
            conn.commit()
            conn.close()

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
        """Возвращает статистику по кэшированным тайлам"""
        conn = self._connect()
        cursor = conn.cursor()

        cursor.execute("SELECT COUNT(*) FROM tiles")
        total_tiles = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM tilesets")
        total_tilesets = cursor.fetchone()[0]

        total_size = 0
        for file_path in self.tiles_dir.glob("*.png"):
            total_size += file_path.stat().st_size

        popular_tiles = []
        if self._has_access_columns:
            cursor.execute('''
                SELECT url, access_count FROM tiles 
                WHERE access_count > 0 
                ORDER BY access_count DESC 
                LIMIT 10
            ''')
            popular_tiles = cursor.fetchall()

        conn.close()

        return {
            'total_tiles': total_tiles,
            'total_tilesets': total_tilesets,
            'total_size_mb': round(total_size / (1024 * 1024), 2),
            'memory_cached': len(self._tile_cache),
            'popular_tiles': popular_tiles,
            'tilesets': self.offline_tilesets
        }

    def clear_cache(self):
        """Очищает кэш тайлов"""
        with self._cache_lock:
            self._tile_cache.clear()
            self._popular_tiles.clear()

        conn = self._connect()
        cursor = conn.cursor()

        cursor.execute("DELETE FROM tiles")
        cursor.execute("DELETE FROM tilesets")
        conn.commit()
        conn.close()

        for file_path in self.tiles_dir.glob("*.png"):
            try:
                file_path.unlink()
            except Exception as e:
                print(f"Ошибка удаления файла {file_path}: {e}")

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
        if name not in self.offline_tilesets:
            return None

        tileset = self.offline_tilesets[name]
        zoom_levels = range(tileset['min_zoom'], tileset['max_zoom'] + 1)
        urls = self._generate_urls_for_area(tileset['bounds'], zoom_levels)

        conn = self._connect()
        cursor = conn.cursor()

        removed_tiles = 0
        removed_files = 0

        for url in urls:
            with self._cache_lock:
                self._tile_cache.pop(url, None)
                self._popular_tiles.discard(url)

            cursor.execute("SELECT filename FROM tiles WHERE url = ?", (url,))
            row = cursor.fetchone()
            cursor.execute("DELETE FROM tiles WHERE url = ?", (url,))
            removed_tiles += cursor.rowcount if cursor.rowcount != -1 else 0

            if row:
                file_path = self.tiles_dir / row[0]
                if file_path.exists():
                    try:
                        file_path.unlink()
                        removed_files += 1
                    except Exception as e:
                        print(f"Ошибка удаления файла {file_path}: {e}")

        cursor.execute("DELETE FROM tilesets WHERE name = ?", (name,))
        conn.commit()
        conn.close()

        self.load_offline_tilesets()
        return removed_tiles, removed_files
