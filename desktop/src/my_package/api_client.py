"""HTTP boundary to the Rust server. There is deliberately no local database fallback."""
import base64
import hashlib
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests

from config import API_TOKEN, API_URL


class ApiError(RuntimeError):
    pass


class ApiUnavailable(ApiError):
    pass


class ApiClient:
    def __init__(self, base_url=None, token=None):
        self.base_url = (base_url or API_URL).rstrip("/")
        self.token = API_TOKEN if token is None else token
        self.auth_failed = False
        self.identity = None

    def request(self, method, path, *, payload=None, binary=False, missing_ok=False, timeout=(5, 30), allow_redirects=False):
        if not self.token.strip():
            raise ApiError("Укажите пароль сервера в настройках карты.")
        if len(self.token.strip().encode("utf-8")) > 4096 or any(ord(char) < 32 or ord(char) == 127 for char in self.token):
            raise ApiError("Некорректный пароль сервера.")
        credentials = base64.b64encode(("map:" + self.token.strip()).encode("utf-8")).decode("ascii")
        headers = {"Authorization": "Bearer " + self.token if self.token.startswith("session.") else "Basic " + credentials}
        try:
            response = requests.request(method, self.base_url + path, json=payload, headers=headers, timeout=timeout, allow_redirects=allow_redirects)
        except requests.RequestException as exc:
            raise ApiUnavailable(f"Сервер карты недоступен: {self.base_url}") from exc
        if missing_ok and response.status_code == 404:
            return None
        if response.status_code == 401:
            self.auth_failed = True
            if path == "/auth/login" and (payload or {}).get("mode") == "user":
                raise ApiError("Неверный логин или пароль пользователя.")
            if self.token.startswith("session."):
                raise ApiError("Сеанс завершён. Войдите в приложение снова.")
            raise ApiError("Неверный пароль сервера. Проверьте его в настройках карты.")
        if not response.ok or 300 <= response.status_code < 400:
            try:
                data = response.json()
                message = data.get("error", response.reason) if isinstance(data, dict) else response.reason
            except ValueError:
                message = response.reason
            raise ApiError(f"Сервер карты: {response.status_code}. {message}")
        if response.status_code == 204:
            return None
        if binary:
            return response.content
        try:
            return response.json()
        except ValueError as exc:
            raise ApiError('Сервер вернул некорректный ответ. Локальные данные сохранены.') from exc

    def login(self, mode, login, password):
        # Login is public; do not attach the supplied user/server password as a legacy credential.
        self.token = "login"
        result = self.request("POST", "/auth/login", payload={"mode": mode, "login": login, "password": password})
        self.token, self.identity = result["token"], result["user"]
        self.auth_failed = False
        return result

    def list_points(self):
        return self.request("GET", "/points")

    def ai_status(self):
        return self.request("GET", "/ai/status")

    def ai_chat(self, prompt, mode, *, api_key="", model="", history=None):
        payload = {"prompt": prompt, "mode": mode}
        if history:
            payload["history"] = history
        if api_key.strip():
            url = urlsplit(self.base_url)
            if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
                raise ApiError("Для передачи ключа ИИ укажите HTTPS-адрес сервера карты.")
            payload.update(api_key=api_key.strip(), model=model.strip())
        return self.request("POST", "/ai/chat", payload=payload, timeout=(5, 90), allow_redirects=False)

    def create_point(self, point):
        return self.request("POST", "/points", payload=point)

    def ai_import_preview(self, paths, *, prompt="", api_key="", model=""):
        if not paths or len(paths) > 100 or sum(Path(path).stat().st_size for path in paths) > 24 * 1024 * 1024:
            raise ApiError("Выберите до 100 файлов общим размером не более 24 MiB.")
        payload = {"files": [{"name": Path(path).name, "data": base64.b64encode(Path(path).read_bytes()).decode("ascii")} for path in paths], "prompt": prompt}
        if api_key.strip():
            url = urlsplit(self.base_url)
            if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
                raise ApiError("Для передачи ключа ИИ укажите HTTPS-адрес сервера карты.")
            payload.update(api_key=api_key.strip(), model=model.strip())
        return self.request("POST", "/ai/import/preview", payload=payload, timeout=(5, 300))

    def ai_import_apply(self, plan):
        return self.request("POST", "/ai/import/apply", payload=plan, timeout=(5, 300))

    def ai_import_review(self, plan):
        return self.request("POST", "/ai/import/review", payload=plan, timeout=(5, 120))

    def ai_actions_apply(self, actions):
        return self.request("POST", "/ai/actions/apply", payload={"actions": actions}, timeout=(5, 120))

    def update_point(self, point):
        return self.request("PUT", "/points/" + quote(point["id"], safe=""), payload=point)

    def import_points(self, points):
        return self.request("POST", "/points/import", payload=points)["points"]

    def import_legacy_archive(self, database, files):
        return self.request("POST", "/archives/legacy/import", payload={
            "database": base64.b64encode(database).decode("ascii"),
            "files": {name: base64.b64encode(data).decode("ascii") for name, data in files.items()},
        })

    def export_legacy_archive(self):
        return self.request("GET", "/archives/legacy/export")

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
