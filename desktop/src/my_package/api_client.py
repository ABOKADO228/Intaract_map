"""HTTP boundary to the Rust server. There is deliberately no local database fallback."""
import base64
import hashlib
from urllib.parse import quote

import requests

from config import API_TOKEN, API_URL


class ApiError(RuntimeError):
    pass


class ApiClient:
    def __init__(self, base_url=None, token=None):
        self.base_url = (base_url or API_URL).rstrip("/")
        self.token = API_TOKEN if token is None else token

    def request(self, method, path, *, payload=None, binary=False, missing_ok=False):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            response = requests.request(method, self.base_url + path, json=payload, headers=headers, timeout=(5, 30))
        except requests.RequestException as exc:
            raise ApiError(f"Сервер карты недоступен: {self.base_url}") from exc
        if missing_ok and response.status_code == 404:
            return None
        if not response.ok:
            try:
                message = response.json().get("error", response.reason)
            except ValueError:
                message = response.reason
            raise ApiError(f"Сервер карты: {response.status_code} — {message}")
        if response.status_code == 204:
            return None
        return response.content if binary else response.json()

    def list_points(self):
        return self.request("GET", "/points")

    def create_point(self, point):
        return self.request("POST", "/points", payload=point)

    def update_point(self, point):
        return self.request("PUT", "/points/" + quote(point["id"], safe=""), payload=point)

    def import_points(self, points):
        return self.request("POST", "/points/import", payload=points)["points"]

    def delete_point(self, point_id):
        self.request("DELETE", "/points/" + quote(point_id, safe=""))

    def clear_points(self):
        self.request("DELETE", "/points")

    def update_colors(self, colors):
        return self.request("POST", "/points/colors", payload=colors)["updated"]

    def upload_file(self, name, data):
        return self.request("POST", "/files", payload={"name": name, "data": base64.b64encode(data).decode("ascii")})["name"]

    def download_file(self, name):
        return self.request("GET", "/files/" + quote(name, safe=""), binary=True, missing_ok=True)

    def cached_tiles(self, urls):
        cached = set()
        for start in range(0, len(urls), 500):
            cached.update(self.request("POST", "/tiles/cached", payload=urls[start:start + 500]))
        return cached

    def upload_tile(self, url, data, added_date):
        self.request("POST", "/tiles", payload={"url": url, "data": base64.b64encode(data).decode("ascii"), "added_date": added_date})

    def download_tile(self, url):
        return self.request("GET", "/tiles/" + hashlib.sha256(url.encode()).hexdigest(), binary=True, missing_ok=True)

    def list_tilesets(self):
        return self.request("GET", "/tilesets")

    def store_tileset(self, name, bounds, min_zoom, max_zoom, created_date):
        self.request("POST", "/tilesets", payload=dict(name=name, bounds=bounds, min_zoom=min_zoom, max_zoom=max_zoom, created_date=created_date))

    def tile_stats(self):
        return self.request("GET", "/tiles/stats")

    def clear_tiles(self):
        self.request("DELETE", "/tiles")

    def remove_tileset(self, name, urls):
        return self.request("POST", "/tilesets/remove", payload={"name": name, "urls": urls})["removed_tiles"]
