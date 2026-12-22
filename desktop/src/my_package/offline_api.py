"""Durable, per-server working copy. Local writes never depend on connectivity."""
import copy
import hashlib
import json
import math
import os
import threading
import uuid
from pathlib import Path

from api_client import ApiError
from document_lock import DocumentLock

_CURRENT = object()


def _file_name(name):
    if not isinstance(name, str) or not name or len(name.encode('utf-8')) > 255 or name in ('.', '..') or any(ord(c) < 32 or ord(c) == 127 or c in '/\\:' for c in name):
        raise ApiError("Некорректное имя вложения.")
    return name


def _write_bytes(path, data):
    temporary = path.with_name(path.name + '.' + str(uuid.uuid4()) + '.tmp')
    try:
        with temporary.open('wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class OfflineApi:
    retains_local_files = True
    def __init__(self, remote, directory):
        self.remote = remote
        self.base_url, self.token = remote.base_url, remote.token
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "offline_points.json"
        self.lock = DocumentLock(self)
        self.sync_lock = threading.Lock()
        self.online = False
        self.error = ""
        self.state = {"version": 1, "points": {}, "pending": {}, "outbox": {}, "uploads": [], "revision": 0}
        with self.lock:
            pass

    def _reload(self):
        if self.path.exists():
            try:
                self.state = json.loads(self.path.read_text(encoding="utf-8"))
                if self.state.get("version") != 1 or not all(isinstance(self.state.get(k), dict) for k in ("points", "pending")):
                    raise ValueError("unsupported local data")
                self.state.setdefault('outbox', {})
                self.state.setdefault('revision', 0)
                self.state.setdefault('uploads', [])
            except (ValueError, OSError) as exc:
                raise ApiError("Локальные данные не прочитаны. Сохраните копию файла offline_points.json перед восстановлением.") from exc

    def _commit(self, state):
        state['revision'] = self.state.get('revision', 0) + 1
        temp = self.path.with_suffix(".tmp")
        with temp.open("w", encoding="utf-8") as output:
            json.dump(state, output, ensure_ascii=False)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp, self.path)
        self.state = state

    def list_points(self):
        with self.lock:
            return copy.deepcopy(list(self.state["points"].values()))

    def _change(self, point_id, point, original=_CURRENT):
        if point is not None:
            lat, lng = point.get('lat'), point.get('lng')
            if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (lat, lng)) or not (-90 <= lat <= 90 and -180 <= lng <= 180):
                raise ApiError("Проверьте координаты точки.")
            for name in (point.get('fileNames') or []) + ([point['fileName']] if point.get('fileName') else []):
                _file_name(name)
        with self.lock:
            state = copy.deepcopy(self.state)
            old = state["pending"].get(point_id)
            base = old["base"] if old else (state["points"].get(point_id) if original is _CURRENT else original)
            change = {"id": str(uuid.uuid4()), "point_id": point_id, "base": base, "point": copy.deepcopy(point)}
            if old and "conflict" in old:
                change["conflict"] = old["conflict"]
            state["pending"][point_id] = change
            if point is None:
                state["points"].pop(point_id, None)
            else:
                state["points"][point_id] = copy.deepcopy(point)
                for name in point.get("fileNames") or []:
                    if (self.directory / "files" / name).is_file() and name not in state["uploads"]:
                        state["uploads"].append(name)
            self._commit(state)

    def create_point(self, point):
        point = dict(point)
        point.setdefault("id", str(uuid.uuid4()))
        self._change(point["id"], point)
        return point

    def update_point(self, point):
        return self.create_point(point)

    def update_point_from(self, point, original):
        self._change(point["id"], point, original)
        return point

    def delete_point_from(self, point_id, original):
        self._change(point_id, None, original)

    def delete_point(self, point_id):
        self._change(point_id, None)

    def clear_points(self):
        for point in self.list_points():
            self.delete_point(point["id"])

    def update_colors(self, colors):
        count = 0
        for p in self.list_points():
            if p["id"] in colors:
                self.update_point({**p, "color": colors[p["id"]]})
                count += 1
        return count

    def import_points(self, points):
        from point_utils import point_identity_key
        existing = self.list_points()
        ids = {p["id"] for p in existing}
        keys = {point_identity_key(p) for p in existing}
        accepted = []
        for point in points:
            point = dict(point)
            point.setdefault("id", str(uuid.uuid4()))
            key = point_identity_key(point)
            if point["id"] in ids or key in keys:
                continue
            accepted.append(self.create_point(point))
            ids.add(point["id"])
            keys.add(key)
        return accepted

    def upload_file(self, name, data):
        # Stable content-addressed names make lost-response retries safe.
        prefix = hashlib.sha256(data).hexdigest()[:24] + "_"
        suffix = Path(name).name.encode('utf-8')[-230:].decode('utf-8', errors='ignore')
        safe_name = _file_name(name if name.startswith(prefix) else prefix + suffix)
        files = self.directory / "files"
        files.mkdir(exist_ok=True)
        with self.lock:
            path = files / safe_name
            if not path.is_file() or path.read_bytes() != data:
                _write_bytes(path, data)
            state = copy.deepcopy(self.state)
            if safe_name not in state["uploads"]:
                state["uploads"].append(safe_name)
                self._commit(state)
        return safe_name

    def download_file(self, name):
        _file_name(name)
        local = self.directory / "files" / name
        if local.is_file():
            return local.read_bytes()
        data = self.remote.download_file(name)
        if data is not None:
            local.parent.mkdir(exist_ok=True)
            _write_bytes(local, data)
        return data

    @property
    def pending_count(self):
        with self.lock:
            return len(self.state["pending"])

    def conflicts(self):
        with self.lock:
            return copy.deepcopy([v for v in self.state["pending"].values() if "conflict" in v])

    def resolve(self, point_id, keep_local):
        with self.lock:
            state = copy.deepcopy(self.state)
            if point_id in state['outbox']:
                raise ApiError('Дождитесь ответа на текущую операцию синхронизации.')
            change = state["pending"][point_id]
            remote = change.pop("conflict")
            if keep_local:
                change["base"], change["id"] = remote, str(uuid.uuid4())
            else:
                state["pending"].pop(point_id)
                if remote is None:
                    state["points"].pop(point_id, None)
                else:
                    state["points"][point_id] = remote
            self._commit(state)

    def sync(self, cancel=lambda: False):
        if not self.sync_lock.acquire(blocking=False):
            return
        try:
            # Test credentials before uploading. Authentication errors preserve the queue.
            self.remote.request("GET", "/health", timeout=(3, 5))
            if self.remote.token.startswith("session."):
                self.remote.identity = self.remote.request("GET", "/auth/me", timeout=(3, 5))
            with self.lock:
                uploads = list(self.state["uploads"])
            for name in uploads:
                if cancel():
                    return
                path = self.directory / "files" / _file_name(name)
                if path.is_file():
                    saved = self.remote.upload_file(name, path.read_bytes())
                    if saved != name:
                        raise ApiError("Конфликт имени вложения. Локальная копия сохранена.")
                elif any(name in (c["point"] or {}).get("fileNames", []) for c in self.state["pending"].values()):
                    raise ApiError("Не найдено локальное вложение. Очередь сохранена: " + name)
                with self.lock:
                    state = copy.deepcopy(self.state)
                    if name in state['uploads']:
                        state["uploads"].remove(name)
                        self._commit(state)
            with self.lock:
                ids = list(dict.fromkeys([*self.state['outbox'], *self.state['pending']]))
            for point_id in ids:
                if cancel():
                    return
                with self.lock:
                    state = copy.deepcopy(self.state)
                    sent = state['outbox'].get(point_id)
                    if sent is None:
                        current = state['pending'].get(point_id)
                        if current is None or 'conflict' in current:
                            continue
                        sent = {k: current[k] for k in ('id', 'point_id', 'base', 'point')}
                        state['outbox'][point_id] = sent
                        self._commit(state)
                    sent = copy.deepcopy(sent)
                # The exact request survives crashes/lost responses. Newer edits stay queued.
                for name in (sent['point'] or {}).get('fileNames') or []:
                    path = self.directory / 'files' / _file_name(name)
                    if path.is_file() and self.remote.upload_file(name, path.read_bytes()) != name:
                        raise ApiError('Конфликт имени вложения. Локальная копия сохранена.')
                payload = sent
                result = self.remote.request("POST", "/sync", payload=payload, timeout=(3, 10))
                if not isinstance(result, dict) or result.get('status') not in ('applied', 'conflict') or 'current' not in result or (result['current'] is not None and (not isinstance(result['current'], dict) or result['current'].get('id') != point_id)):
                    raise ApiError('Некорректный ответ синхронизации. Очередь сохранена.')
                with self.lock:
                    state = copy.deepcopy(self.state)
                    if state['outbox'].get(point_id, {}).get('id') != sent['id']:
                        continue
                    state['outbox'].pop(point_id)
                    current = state["pending"].get(sent["point_id"])
                    if current is None:
                        continue
                    if result["status"] == "conflict":
                        current["conflict"] = result["current"]
                    elif current["id"] == sent["id"]:
                        state["pending"].pop(sent["point_id"])
                        if result["current"] is None:
                            state["points"].pop(sent["point_id"], None)
                        else:
                            state["points"][sent["point_id"]] = result["current"]
                    else:
                        current["base"] = result["current"]
                        current["id"] = str(uuid.uuid4())
                    self._commit(state)
            if cancel():
                return
            with self.lock:
                revision = self.state['revision']
            remote = self.remote.list_points()
            if not isinstance(remote, list) or any(not isinstance(p, dict) or not isinstance(p.get('id'), str) or not p.get('id') or not all(isinstance(p.get(k), (int,float)) and math.isfinite(p[k]) for k in ('lat','lng')) for p in remote) or len({p['id'] for p in remote}) != len(remote):
                raise ApiError('Сервер вернул некорректный список точек. Локальная копия сохранена.')
            with self.lock:
                state = copy.deepcopy(self.state)
                if state['revision'] != revision:
                    return
                state["points"] = {p["id"]: p for p in remote if p["id"] not in state["pending"]}
                for pid, change in state["pending"].items():
                    if change["point"] is not None:
                        state["points"][pid] = change["point"]
                self._commit(state)
            self.online, self.error = True, ""
        except (ApiError, OSError) as exc:
            self.online, self.error = False, str(exc)
        finally:
            self.sync_lock.release()

    def __getattr__(self, name):
        return getattr(self.remote, name)

    def ai_chat(self, *args, **kwargs):
        self._require_assistant_connection()
        return self.remote.ai_chat(*args, **kwargs)

    def _require_assistant_connection(self):
        self.sync()
        if not self.online:
            raise ApiError("Для новых ответов ИИ нужно подключение к серверу. История доступна на устройстве.")
        if self.pending_count:
            raise ApiError("Сначала завершите синхронизацию и выберите версии конфликтующих точек.")

    def ai_import_preview(self, *args, **kwargs):
        self._require_assistant_connection()
        return self.remote.ai_import_preview(*args, **kwargs)

    def ai_import_apply(self, plan):
        self._require_assistant_connection()
        result = self.remote.ai_import_apply(plan)
        self.sync()
        return result

    def ai_import_review(self, plan):
        self._require_assistant_connection()
        return self.remote.ai_import_review(plan)

    def export_legacy_archive(self):
        self.sync()
        if not self.online or self.pending_count:
            raise ApiError('Сначала завершите синхронизацию. Для экспорта локальных данных без сети выберите ZIP/GDDF.')
        return self.remote.export_legacy_archive()
