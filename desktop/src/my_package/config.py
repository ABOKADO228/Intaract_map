import os
import sys
from pathlib import Path
from urllib.parse import urlencode
from client_settings import load_settings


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

SETTINGS_PATH = DATA_DIR / "client_settings.json"
CLIENT_SETTINGS = load_settings(SETTINGS_PATH)
API_URL = CLIENT_SETTINGS["server_url"]
API_TOKEN = CLIENT_SETTINGS["server_token"]
CARTO_API_KEY = CLIENT_SETTINGS["carto_key"]


def make_online_basemap(api_key):
    attribution = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    return {"name": "CartoDB Voyager" if api_key else "OpenStreetMap",
            "url": ("https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png?" + urlencode({"key": api_key})) if api_key else "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            "options": {"attribution": attribution + (' &copy; <a href="https://carto.com/attributions">CARTO</a>' if api_key else ""),
                        "minZoom": 0, "maxZoom": 18}}


ONLINE_BASEMAP = make_online_basemap(CARTO_API_KEY)
