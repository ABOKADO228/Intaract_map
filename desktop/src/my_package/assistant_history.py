"""Local chat sessions. Only conversation fields are persisted, never credentials."""
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import uuid


class HistoryError(RuntimeError):
    pass


class AssistantHistory:
    def __init__(self, path):
        self.path = Path(path)
        self.sessions = []
        self.drafts = {}
        self.error = ""
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if data.get("version") != 1 or not isinstance(data.get("sessions"), list):
                    raise ValueError("Invalid history format")
                for session in data["sessions"]:
                    if not isinstance(session.get("id"), str) or not isinstance(session.get("title"), str) or not isinstance(session.get("updated_at"), str) or not isinstance(session.get("messages"), list):
                        raise ValueError("Invalid session")
                    for message in session["messages"]:
                        if message.get("role") not in {"user", "assistant"} or not isinstance(message.get("content"), str):
                            raise ValueError("Invalid message")
                        if "points" in message and (not isinstance(message["points"], list) or not all(isinstance(p, dict) for p in message["points"])):
                            raise ValueError("Invalid proposals")
                        if "actions" in message and (not isinstance(message["actions"], list) or not all(isinstance(a, dict) for a in message["actions"])):
                            raise ValueError("Invalid actions")
                        if "focus_ids" in message and (not isinstance(message["focus_ids"], list) or not all(isinstance(i, str) for i in message["focus_ids"])):
                            raise ValueError("Invalid focus ids")
                drafts = data.get("drafts", {})
                if not isinstance(drafts, dict) or not all(isinstance(key, str) and isinstance(value, str) for key, value in drafts.items()):
                    raise ValueError("Invalid drafts")
                self.sessions = data["sessions"]
                self.drafts = drafts
        except (OSError, ValueError, TypeError, AttributeError):
            self.error = "Не удалось прочитать историю. Файл сохранён без изменений. Можно очистить историю целиком."

    def get(self, session_id):
        return next((s for s in self.sessions if s["id"] == session_id), None)

    def _commit(self, sessions, *, reset=False, drafts=None):
        if self.error and not reset:
            raise HistoryError(self.error)
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, prefix="assistant-history-", suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                json.dump({"version": 1, "sessions": sessions, "drafts": self.drafts if drafts is None else drafts}, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except (OSError, TypeError, ValueError) as error:
            raise HistoryError("Не удалось сохранить историю на устройстве. Проверьте место на диске и права доступа.") from error
        finally:
            if temporary is not None and temporary.exists():
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        self.sessions = sessions
        if drafts is not None:
            self.drafts = drafts
        self.error = ""

    def draft(self, session_id):
        return self.drafts.get(session_id or "__new__", "")

    def set_draft(self, session_id, text):
        key = session_id or "__new__"
        if self.drafts.get(key, "") == text:
            return
        drafts = dict(self.drafts)
        if text:
            drafts[key] = text
        else:
            drafts.pop(key, None)
        self._commit(self.sessions, drafts=drafts)

    def append(self, session_id, prompt, mode, reply):
        sessions = copy.deepcopy(self.sessions)
        session = next((s for s in sessions if s["id"] == session_id), None)
        now = datetime.now(timezone.utc).isoformat()
        if session is None:
            session = {"id": str(uuid.uuid4()), "title": prompt[:60], "created_at": now, "updated_at": now, "messages": []}
            sessions.append(session)
        assistant_message = {
            "role": "assistant",
            "content": reply["answer"],
            "mode": mode,
            "points": copy.deepcopy(reply.get("points") or []),
            "demo": bool(reply.get("demo", False)),
            "applied": False,
        }
        if reply.get("actions"):
            assistant_message["actions"] = copy.deepcopy(reply["actions"])
        if reply.get("focus_ids"):
            assistant_message["focus_ids"] = list(reply["focus_ids"])
        if reply.get("tools_used"):
            assistant_message["tools_used"] = list(reply["tools_used"])
        session["messages"].extend([
            {"role": "user", "content": prompt, "mode": mode},
            assistant_message,
        ])
        session["updated_at"] = now
        drafts = dict(self.drafts)
        drafts.pop(session_id or "__new__", None)
        self._commit(sessions, drafts=drafts)
        return session["id"]

    def mark_applied(self, session_id, count, message_index=None, *, note=None):
        sessions = copy.deepcopy(self.sessions)
        session = next((s for s in sessions if s["id"] == session_id), None)
        if session and session["messages"]:
            index = len(session["messages"]) - 1 if message_index is None else message_index
            if not isinstance(index, int) or not 0 <= index < len(session["messages"]):
                raise HistoryError("Предложение не найдено в истории.")
            message = session["messages"][index]
            if message["role"] != "assistant" or message.get("applied"):
                raise HistoryError("Предложение уже применено или недоступно.")
            message["applied"] = True
            message["content"] += "\n" + (note if note else f"Добавлено точек: {count}. Дубликаты пропущены.")
            self._commit(sessions)

    def delete(self, session_id):
        drafts = dict(self.drafts)
        drafts.pop(session_id, None)
        self._commit([s for s in self.sessions if s["id"] != session_id], drafts=drafts)

    def clear(self):
        self._commit([], reset=True, drafts={})

    def context(self, session_id):
        session = self.get(session_id)
        if not session:
            return []
        result = []
        size = 0
        for message in reversed(session["messages"][-20:]):
            content = message["content"]
            if message["role"] == "assistant" and message.get("points"):
                content = json.dumps({"answer": content, "points": message["points"], "applied": message.get("applied", False)}, ensure_ascii=False)
            size += len(content.encode("utf-8"))
            if size > 48000:
                break
            result.insert(0, {"role": message["role"], "content": content})
        return result
