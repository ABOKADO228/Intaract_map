import os
import sys
from pathlib import Path
from urllib.parse import urlencode


API_URL = os.environ.get("MAP_API_URL", "http://127.0.0.1:8080").rstrip("/")
API_TOKEN = os.environ.get("MAP_API_TOKEN", "")

CARTO_API_KEY = os.environ.get("CARTO_API_KEY", "").strip()
ONLINE_BASEMAP = {
    "name": "OpenStreetMap",
    "url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    "options": {
        "attribution": '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
        "minZoom": 0,
        "maxZoom": 18,
    },
}
if CARTO_API_KEY:
    ONLINE_BASEMAP = {
        "name": "CartoDB Voyager",
        "url": "https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png?"
        + urlencode({"key": CARTO_API_KEY}),
        "options": {
            **ONLINE_BASEMAP["options"],
            "attribution": ONLINE_BASEMAP["options"]["attribution"]
            + ' &copy; <a href="https://carto.com/attributions">CARTO</a>',
        },
    }


def _resource_base() -> Path:
    """Возвращает корень встроенных ресурсов приложения.

    * В замороженном приложении (PyInstaller) ресурсы читаются из ``_MEIPASS``
      или из папки рядом с исполняемым файлом.
    * В режиме разработки используем каталог, где лежит текущий модуль.
    """

    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent

    return Path(__file__).resolve().parent


def _persistent_base() -> Path:
    """Возвращает каталог, где можно безопасно хранить пользовательские данные."""

    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent

    return Path(__file__).resolve().parent


BASE_DIR = _resource_base()
PERSISTENT_BASE_DIR = _persistent_base()
DATA_DIR = PERSISTENT_BASE_DIR / "data"
FILE_DIR = DATA_DIR / "files"
RESOURCES_DIR = BASE_DIR / "html_templates"


for directory in (DATA_DIR, FILE_DIR):
    Path(directory).mkdir(parents=True, exist_ok=True)
