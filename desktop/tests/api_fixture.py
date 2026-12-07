"""In-memory API double for domain tests; runtime always uses the Rust HTTP service."""
import copy
from pathlib import Path
from data_manager import DataManager as RemoteDataManager
from point_utils import point_identity_key


class MemoryApi:
    def __init__(self):
        self.points = {}
        self.files = {}
        self.tiles = {}
        self.tilesets = {}

    def list_points(self):
        return copy.deepcopy(list(self.points.values()))

    def create_point(self, point):
        self.points[point["id"]] = copy.deepcopy(point)
        return copy.deepcopy(point)

    def update_point(self, point):
        return self.create_point(point)

    def import_points(self, points):
        imported = []
        for point in points:
            if point["id"] not in self.points and not any(point_identity_key(p) == point_identity_key(point) for p in self.points.values()):
                imported.append(self.create_point(point))
        return imported

    def delete_point(self, point_id):
        point = self.points.pop(point_id)
        for name in point.get("fileNames", []):
            if not any(name in p.get("fileNames", []) for p in self.points.values()):
                self.files.pop(name, None)

    def clear_points(self):
        self.points.clear()
        self.files.clear()

    def update_colors(self, colors):
        count = 0
        for key, color in colors.items():
            if key in self.points:
                self.points[key]["color"] = color
                count += 1
        return count

    def upload_file(self, name, data):
        import uuid
        if name in self.files and self.files[name] != data:
            name = f"{uuid.uuid4()}_{name}"
        self.files[name] = data
        return name

    def download_file(self, name):
        return self.files.get(name)

    def cached_tiles(self, urls):
        return set(urls).intersection(self.tiles)

    def upload_tile(self, url, data, added_date):
        self.tiles[url] = data

    def download_tile(self, url):
        return self.tiles.get(url)

    def list_tilesets(self):
        return copy.deepcopy(self.tilesets)

    def tile_stats(self):
        return dict(total_tiles=len(self.tiles), total_tilesets=len(self.tilesets), total_size_mb=0, popular_tiles=[], tilesets=self.list_tilesets())


_apis = {}
def DataManager(path):
    key = str(Path(path).resolve())
    if key not in _apis or not (Path(path) / "files").exists():
        _apis[key] = MemoryApi()
    return RemoteDataManager(path, api=_apis[key])
