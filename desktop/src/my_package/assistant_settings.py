"""Device-local assistant preferences, separate from conversation history."""
import json
import os
from pathlib import Path
import tempfile


def load_assistant_settings(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"model": "", "remember_api_key": False, "api_key": ""}
    if not isinstance(data, dict):
        raise ValueError("Invalid assistant settings")
    remembered = data.get("remember_api_key") is True
    return {"model": str(data.get("model", "")), "remember_api_key": remembered,
            "api_key": str(data.get("api_key", "")) if remembered else ""}


def save_assistant_settings(path, *, model, remember_api_key, api_key):
    path = Path(path)
    data = {"model": model.strip(), "remember_api_key": bool(remember_api_key),
            "api_key": api_key.strip() if remember_api_key else ""}
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
