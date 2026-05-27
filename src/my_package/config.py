import os
import shutil
import sys
from pathlib import Path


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


def _seed_persistent_data_dir() -> None:
    """Первый запуск exe получает стартовые данные из сборки, не затирая рабочую БД."""

    if not getattr(sys, "frozen", False):
        return

    bundled_data_dir = BASE_DIR / "data"
    if not bundled_data_dir.exists() or (DATA_DIR / "data.db").exists():
        return

    for source in bundled_data_dir.iterdir():
        target = DATA_DIR / source.name
        try:
            if source.is_dir():
                shutil.copytree(source, target, dirs_exist_ok=True)
            elif not target.exists():
                shutil.copy2(source, target)
        except OSError as exc:
            print(f"Не удалось перенести стартовые данные {source}: {exc}")


for directory in (DATA_DIR, FILE_DIR):
    Path(directory).mkdir(parents=True, exist_ok=True)

_seed_persistent_data_dir()
