"""Local connection preferences. Secrets are persisted only with explicit opt-in."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit


def normalize_server_url(value):
    value = value.strip().rstrip("/")
    try:
        url = urlsplit(value)
        _ = url.port
    except ValueError as error:
        raise ValueError("Проверьте адрес и порт сервера.") from error
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("Укажите HTTP/HTTPS-адрес сервера без пароля и параметров, например https://map.example.ru.")
    return value


def load_settings(path):
    defaults = {"server_url": os.environ.get("MAP_API_URL", "http://127.0.0.1:8080").rstrip("/"),
                "server_token": os.environ.get("MAP_SERVER_PASSWORD", os.environ.get("MAP_API_TOKEN", "")),
                "carto_key": os.environ.get("CARTO_API_KEY", "").strip(), "remember_keys": False}
    try:
        saved = json.loads(Path(path).read_text(encoding="utf-8"))
        defaults["server_url"] = normalize_server_url(saved["server_url"])
        defaults["remember_keys"] = saved.get("remember_keys") is True
        for field in ("server_token",):
            defaults[field] = str(saved.get(field, "")) if defaults["remember_keys"] else ""
        if defaults["server_token"].startswith("session.") and isinstance(saved.get("user"), dict):
            defaults["user"] = saved["user"]
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return defaults


def save_settings(path, settings):
    path = Path(path)
    remembered = bool(settings.get("remember_keys"))
    data = {"server_url": normalize_server_url(settings["server_url"]), "remember_keys": remembered,
            "server_token": settings.get("server_token", "").strip() if remembered else ""}
    if remembered and data["server_token"].startswith("session.") and isinstance(settings.get("user"), dict):
        data["user"] = settings["user"]
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp") as handle:
            temp = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def server_cache_dir(root, server_url):
    # Keep the existing local cache. Different remote servers must not reuse attachments by filename.
    url = normalize_server_url(server_url)
    if url in {"http://127.0.0.1:8080", "http://localhost:8080"}:
        return Path(root)
    return Path(root) / "servers" / hashlib.sha256(url.encode()).hexdigest()[:20]
