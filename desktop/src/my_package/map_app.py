import json
import os
import re
import sys
from pathlib import Path

from PyQt5.QtCore import Qt, QUrl, QTimer, QThread
from PyQt5.QtWebChannel import QWebChannel
from PyQt5.QtWebEngineWidgets import QWebEngineView
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QSpinBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
    QTabWidget,
    QListWidget,
    QListWidgetItem,
)

from bridge import Bridge
from api_client import ApiError
from assistant_dialog import AssistantDialog
from config import BASE_DIR, RESOURCES_DIR, CLIENT_SETTINGS, make_online_basemap
from dialog import DialogWindow
from download_thread import DownloadThread
from measurement_import import is_supported_measurement_file
from local_tiles import LocalTileManager as TileManager
from sync_worker import SyncWorker
from html_json import script_json
from local_web_page import harden_view
from accounts_ui import UsersTab, AccountTask, ProfileTab, ServerSettingsTab, AccountPanel


def _first_existing(paths):
    for path in paths:
        if path.exists():
            return path
    return None


def _runtime_base() -> Path:
    """Корень ресурсов в рантайме (frozen или dev)."""

    return Path(BASE_DIR)


def _configure_webengine_process_path():
    """Установить путь до QtWebEngineProcess, если он был упакован PyInstaller."""

    base_dir = _runtime_base()
    process_name = "QtWebEngineProcess.exe" if os.name == "nt" else "QtWebEngineProcess"
    candidates = [
        base_dir / process_name,
        base_dir / "PyQt5" / "Qt" / "bin" / process_name,
        base_dir / "PyQt5" / "Qt" / "libexec" / process_name,
        base_dir / "PyQt5" / "Qt5" / "bin" / process_name,
        base_dir / "PyQt5" / "Qt5" / "libexec" / process_name,
    ]

    for candidate in candidates:
        if candidate.exists():
            os.environ.setdefault("QTWEBENGINEPROCESS_PATH", str(candidate))
            break


def _frozen_base_candidates() -> list[Path]:
    """Кандидаты базовых путей для упакованного приложения.

    В режиме onedir PyInstaller располагает зависимости рядом с exe или в
    подпапке ``_internal``. В режиме onefile используется ``_MEIPASS``. Чтобы
    покрыть оба варианта, возвращаем список возможных корней для поиска
    ресурсов QtWebEngine.
    """

    candidates: list[Path] = []

    runtime_base = _runtime_base()
    candidates.append(runtime_base)

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass))

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir)
        candidates.append(exe_dir / "_internal")

    return candidates


def _configure_webengine_resources():
    """Указать Qt путь к ресурсам и локалям WebEngine из упакованной папки."""

    base_candidates = _frozen_base_candidates()

    resource_candidates: list[Path] = []
    locale_candidates: list[Path] = []

    for base_dir in base_candidates:
        resource_candidates.extend(
            [
                base_dir / "resources",
                base_dir / "PyQt5" / "Qt5" / "resources",
                base_dir / "PyQt5" / "Qt" / "resources",
                base_dir / "PyQt6" / "Qt6" / "resources",
                base_dir,
            ]
        )

        locale_candidates.extend(
            [
                base_dir / "resources" / "qtwebengine_locales",
                base_dir / "qtwebengine_locales",
                base_dir / "PyQt5" / "Qt5" / "resources" / "qtwebengine_locales",
                base_dir / "PyQt5" / "Qt" / "resources" / "qtwebengine_locales",
                base_dir / "PyQt5" / "Qt5" / "translations" / "qtwebengine_locales",
                base_dir / "PyQt5" / "Qt" / "translations" / "qtwebengine_locales",
                base_dir / "PyQt6" / "Qt6" / "resources" / "qtwebengine_locales",
                base_dir / "PyQt6" / "Qt6" / "translations" / "qtwebengine_locales",
            ]
        )

    if "QTWEBENGINE_RESOURCES_PATH" not in os.environ:
        resources_dir = _first_existing(
            [path for path in resource_candidates if (path / "qtwebengine_resources.pak").exists()]
        )
        if resources_dir:
            os.environ["QTWEBENGINE_RESOURCES_PATH"] = str(resources_dir)

    if "QTWEBENGINE_LOCALES_PATH" not in os.environ:
        locales_dir = _first_existing(
            [path for path in locale_candidates if path.exists() and any(path.glob("*.pak"))]
        )
        if locales_dir:
            os.environ["QTWEBENGINE_LOCALES_PATH"] = str(locales_dir)


_configure_webengine_process_path()
_configure_webengine_resources()


class MapApp(QMainWindow):
    def __init__(self, data_manager, settings=None):
        super().__init__()
        self.data_manager = data_manager
        self.points = data_manager.current_data
        self.client_settings = settings or {**CLIENT_SETTINGS, "server_url": getattr(data_manager.api, "base_url", CLIENT_SETTINGS["server_url"]), "server_token": getattr(data_manager.api, "token", CLIENT_SETTINGS["server_token"])}
        self.online_basemap = make_online_basemap(self.client_settings["carto_key"])
        self.point_mode = False
        self.tile_manager = TileManager(data_manager.data_path, api=data_manager.api)
        self.tile_manager.api_key = self.client_settings["carto_key"]
        self.download_thread = None
        self.current_mode = "online"
        self.current_bounds = None
        self.current_zoom = 12
        self.point_dialog_was_saved = False
        self.point_dialog_open = False
        self.last_imported_point_ids = []
        self.relogin = False
        self.logout_worker = None
        self.session_close_timer = QTimer(self)
        self.session_close_timer.timeout.connect(self.finish_session_close)

        self.setup_ui()
        self.setup_web_channel()
        self.load_map_html()
        self.sync_worker = None
        self.closing_after_sync = False
        if hasattr(type(data_manager.api), "sync"):
            self.sync_button = QPushButton("Офлайн · изменения сохраняются на устройстве")
            self.sync_button.clicked.connect(self.show_sync_status)
            self.statusBar().addPermanentWidget(self.sync_button)
            self.sync_timer = QTimer(self)
            self.sync_timer.timeout.connect(self.start_sync)
            self.sync_timer.start(15000)
            QTimer.singleShot(0, self.start_sync)

    def start_sync(self):
        if self.sync_worker is not None:
            return
        self.sync_worker = SyncWorker(self.data_manager.api, self)
        self.sync_worker.finished.connect(self.sync_finished)
        self.sync_worker.start()

    def sync_finished(self):
        self.sync_worker.deleteLater()
        self.sync_worker = None
        api = self.data_manager.api
        remote = getattr(api, "remote", api)
        if getattr(remote, "auth_failed", False):
            self.end_session()
            return
        if getattr(self, "users_tab", None) is not None:
            allowed = (remote.identity or {}).get("role") == "admin"
            self.admin_menu.menuAction().setVisible(allowed)
            self.tabs.setTabVisible(1, allowed)
            self.tabs.setTabVisible(3, allowed)
            if not allowed and self.tabs.currentWidget() in (self.users_tab, self.server_tab):
                self.tabs.setCurrentIndex(0)
        status = "На связи" if api.online else "Офлайн"
        self.sync_button.setText(f"{status} · Ждут отправки: {api.pending_count} · Конфликты: {len(api.conflicts())}")
        if not self.point_dialog_open:
            self.data_manager.load_data()
            updated = self.data_manager.current_data
            if updated != self.points:
                self.points = updated
                self.map_view.page().runJavaScript("updatePoints(" + json.dumps(updated, ensure_ascii=False) + ");")
        if self.closing_after_sync:
            self.close()

    def show_sync_status(self):
        api = self.data_manager.api
        conflicts = api.conflicts()
        if conflicts:
            change = conflicts[0]
            box = QMessageBox(self)
            box.setWindowTitle("Выберите версию точки")
            def describe(point):
                return f"{point.get('name') or 'Без названия'} · {point['lat']}, {point['lng']} · глубина {point.get('deep') or '—'}" if point else "Точка удалена"
            box.setText("Точку изменили на другом устройстве.\n\nНа устройстве: " + describe(change["point"]) + "\nНа сервере: " + describe(change["conflict"]))
            box.setDetailedText(json.dumps({"На устройстве":change["point"],"На сервере":change["conflict"]}, ensure_ascii=False, indent=2))
            local = box.addButton("Оставить мою версию", QMessageBox.AcceptRole)
            remote = box.addButton("Принять с сервера", QMessageBox.DestructiveRole)
            box.addButton("Позже", QMessageBox.RejectRole)
            box.exec_()
            if box.clickedButton() in (local, remote):
                api.resolve(change["point_id"], box.clickedButton() == local)
                self.start_sync()
        else:
            QMessageBox.information(self, "Синхронизация", f"На устройстве сохранено точек: {len(api.list_points())}.\nЖдут отправки: {api.pending_count}.\nИзменения отправляются автоматически при восстановлении связи.\n\n" + api.error)
            self.start_sync()

    def closeEvent(self, event):
        if self.logout_worker is not None or any(panel.worker is not None for panel in self.findChildren(AccountPanel)):
            self.statusBar().showMessage("Дождитесь завершения операции с учётной записью.")
            event.ignore()
        elif getattr(self, "sync_worker", None) is not None:
            self.closing_after_sync = True
            self.sync_timer.stop()
            self.sync_worker.requestInterruption()
            self.statusBar().showMessage("Завершаем текущую синхронизацию. Локальные изменения сохранены.")
            event.ignore()
        elif self.download_thread and self.download_thread.isRunning():
            self.statusBar().showMessage("Дождитесь завершения загрузки карты.")
            event.ignore()
        else:
            super().closeEvent(event)

    def setup_ui(self):
        self.setWindowTitle("Intaract Map Desktop")
        self.resize(1200, 800)
        self.center_window()

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.setSpacing(5)

        self.map_view = QWebEngineView()
        harden_view(self.map_view)
        profile = self.map_view.page().profile()
        # This is a native app, not a website. Qt's browser UA is blocked by OSM
        # even with an application suffix, and file:// pages have no web Referer.
        profile.setHttpUserAgent(
            "IntaractMap/0.0.3 (+https://github.com/ABOKADO228/Intaract_map; desktop native app)"
        )
        # Start a fresh persistent HTTP cache so old HTTP-200 block images are
        # not reused. Points, saved areas and WebEngine storage stay in place.
        profile.setCachePath(str(Path(self.data_manager.data_path) / "webengine-http-native-v1"))
        self.map_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(self.map_view, 1)

        self.statusBar().showMessage("Карта подгружается при просмотре. Скачивание нужно только для работы без связи.")
        self.setup_toolbar(layout)
        remote = getattr(self.data_manager.api, "remote", self.data_manager.api)
        identity = getattr(remote, "identity", None)
        if identity:
            self.tabs = QTabWidget()
            self.takeCentralWidget()
            self.tabs.addTab(central_widget, "Карта")
            self.users_tab = UsersTab(remote, self)
            self.profile_tab = ProfileTab(remote, self)
            self.server_tab = ServerSettingsTab(remote, self)
            self.tabs.addTab(self.users_tab, "Пользователи")
            self.tabs.addTab(self.profile_tab, "Профиль")
            self.tabs.addTab(self.server_tab, "Настройки сервера")
            for panel in (self.users_tab, self.profile_tab, self.server_tab):
                panel.session_ended.connect(self.end_session)
            self.tabs.tabBar().hide()
            self.tabs.currentChanged.connect(lambda index: self.users_tab.load_users() if index == 1 else None)
            self.setCentralWidget(self.tabs)
            self.normal_menu = self.menuBar().addMenu("Меню")
            self.normal_menu.addAction("Карта", lambda: self.tabs.setCurrentIndex(0))
            self.normal_menu.addAction("Профиль", lambda: self.tabs.setCurrentWidget(self.profile_tab))
            self.normal_menu.addAction("Точки на карте", self.show_point_search)
            self.normal_menu.addAction("Карты и синхронизация", self.show_maps_menu)
            self.normal_menu.addSeparator()
            self.normal_menu.addAction("Выйти / сменить сервер", self.logout)
            self.admin_menu = self.menuBar().addMenu("Админ-меню")
            self.admin_menu.addAction("Пользователи", lambda: self.tabs.setCurrentWidget(self.users_tab))
            self.admin_menu.addAction("Настройки сервера", lambda: self.tabs.setCurrentWidget(self.server_tab))
            self.admin_menu.menuAction().setVisible(identity.get("role") == "admin")
            self.tabs.setTabVisible(1, identity.get("role") == "admin")
            self.tabs.setTabVisible(3, identity.get("role") == "admin")
            logout = QPushButton("Выйти · " + ("Администратор" if identity.get("internal") else identity["login"]))
            logout.clicked.connect(self.logout)
            self.statusBar().addPermanentWidget(logout)

    def show_point_search(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Точки на карте")
        dialog.resize(640, 580)
        layout = QVBoxLayout(dialog)
        query = QLineEdit(); query.setPlaceholderText("Название, координаты, глубина или комментарий")
        layout.addWidget(query)
        count = QLabel(); layout.addWidget(count)
        rows = QListWidget(); layout.addWidget(rows, 1)
        def refresh():
            rows.clear()
            terms = query.text().casefold().replace("ё", "е").split()
            points = self.data_manager.current_data
            for point in sorted(points, key=lambda p: (p.get("name") or "").casefold()):
                text = " ".join(str(point.get(k) or "") for k in ("id", "name", "lat", "lng", "deep", "filters", "debit", "comments")).casefold().replace("ё", "е")
                if all(term in text for term in terms):
                    item = QListWidgetItem(f"{point.get('name') or 'Без названия'}\n{point['lat']}, {point['lng']} · {point.get('deep') or '—'} м")
                    item.setData(Qt.UserRole, point); rows.addItem(item)
            count.setText(f"Найдено: {rows.count()} из {len(points)}")
        def select(edit=False):
            item = rows.currentItem()
            if item is None: return
            point = item.data(Qt.UserRole); dialog.accept(); self.tabs.setCurrentIndex(0)
            if edit: self.edit_point(point["id"])
            else: self.focus_map_on(point["lat"], point["lng"])
        query.textChanged.connect(refresh); rows.itemDoubleClicked.connect(lambda _: select())
        controls = QHBoxLayout()
        for title, action in [("На карте", lambda: select()), ("Изменить", lambda: select(True)), ("Закрыть", dialog.reject)]:
            button = QPushButton(title); button.clicked.connect(action); controls.addWidget(button)
        layout.addLayout(controls); refresh(); dialog.exec_()

    def show_maps_menu(self):
        dialog = QDialog(self); dialog.setWindowTitle("Карты и синхронизация"); dialog.resize(480, 340)
        layout = QVBoxLayout(dialog)
        api = self.data_manager.api
        layout.addWidget(QLabel(f"Точек: {len(self.points)} · Ждут отправки: {getattr(api, 'pending_count', 0)}"))
        for title, action in [("Синхронизация и конфликты", self.show_sync_status), ("Скачанные карты", self.show_offline_stats), ("Скачать видимую область", self.download_visible_area), ("Очистить временный кэш", self.clear_browsing_cache)]:
            button = QPushButton(title); button.clicked.connect(action); layout.addWidget(button)
        dialog.exec_()

    def logout(self):
        if self.logout_worker is not None:
            return
        remote = getattr(self.data_manager.api, "remote", self.data_manager.api)
        self.logout_worker = AccountTask(lambda: remote.request("POST", "/auth/logout"), self)
        self.logout_worker.finished.connect(self.logout_finished)
        self.logout_worker.start()

    def logout_finished(self):
        self.logout_worker.deleteLater()
        self.logout_worker = None
        self.end_session()

    def end_session(self):
        self.relogin = True
        self.centralWidget().setEnabled(False)
        self.sync_timer.stop()
        for dialog in self.findChildren(QDialog):
            dialog.setEnabled(False)
        self.session_close_timer.start(250)
        self.finish_session_close()

    def finish_session_close(self):
        if any(worker.isRunning() for worker in self.findChildren(QThread)):
            return
        for dialog in self.findChildren(QDialog):
            dialog.reject()
        self.session_close_timer.stop()
        self.close()

    def center_window(self):
        frame_geometry = self.frameGeometry()
        center_point = QApplication.primaryScreen().availableGeometry().center()
        frame_geometry.moveCenter(center_point)
        self.move(frame_geometry.topLeft())

    def setup_toolbar(self, layout):
        toolbar = QWidget()
        toolbar_layout = QVBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(5)

        point_tools_layout = QHBoxLayout()
        exchange_tools_layout = QHBoxLayout()
        map_tools_layout = QHBoxLayout()
        point_tools_layout.setContentsMargins(0, 0, 0, 0)
        exchange_tools_layout.setContentsMargins(0, 0, 0, 0)
        map_tools_layout.setContentsMargins(0, 0, 0, 0)

        self.btn_add_point = QPushButton("Добавить точку")
        self.btn_add_point.clicked.connect(self.enable_add_point_mode)
        self.btn_add_point_by_coords = QPushButton("Добавить по координатам")
        self.btn_add_point_by_coords.clicked.connect(self.prompt_coordinates)
        self.btn_del_point = QPushButton("Удалить выбранные точки")
        self.btn_del_point.clicked.connect(self.remove_selected_points)
        self.btn_edit_point = QPushButton("Изменить выбранную точку")
        self.btn_edit_point.clicked.connect(self.request_point_edit)
        self.btn_export_points = QPushButton("Экспорт данных")
        self.btn_export_points.clicked.connect(self.export_points)
        self.btn_export_points.setToolTip(
            "ZIP/RAR: точки и файлы. GDDF: только точки."
        )
        self.btn_import_points = QPushButton("Импорт данных")
        self.btn_import_points.clicked.connect(self.import_points)
        self.btn_import_points.setToolTip(
            "Импорт ZIP/RAR-архива с файлами или обычного GDDF."
        )
        self.btn_import_measurements = QPushButton("Импорт замеров")
        self.btn_import_measurements.clicked.connect(self.import_measurement_files_dialog)
        self.btn_import_measurements.setToolTip(
            "Разбор файлов .gis, .las, .car через ИИ с проверкой перед сохранением."
        )
        self.btn_show_last_import = QPushButton("Показать импорт")
        self.btn_show_last_import.clicked.connect(self.show_last_imported_points)
        self.btn_show_last_import.setToolTip(
            "Выделить и приблизить точки, добавленные последним импортом."
        )
        self.btn_assistant = QPushButton("ИИ-помощник")
        self.btn_assistant.clicked.connect(self.open_assistant)

        self.btn_download_map = QPushButton("Скачать офлайн-карту")
        self.btn_download_map.clicked.connect(self.download_offline_map)

        self.btn_download_visible = QPushButton("Скачать видимую область")
        self.btn_download_visible.clicked.connect(self.download_visible_area)

        self.btn_offline_stats = QPushButton("Скачанные карты")
        self.btn_offline_stats.clicked.connect(self.show_offline_stats)

        self.btn_delete_area = QPushButton("Удалить область из кэша")
        self.btn_delete_area.clicked.connect(self.remove_offline_area)
        self.btn_clear_browsing_cache = QPushButton("Очистить временный кэш")
        self.btn_clear_browsing_cache.setToolTip("Кэш просмотра — до 200 МБ, старые фрагменты удаляются автоматически. Скачанные области и точки сохранятся.")
        self.btn_clear_browsing_cache.clicked.connect(self.clear_browsing_cache)
        self.btn_settings = QPushButton("Сменить подключение")
        self.btn_settings.clicked.connect(self.open_settings)

        point_buttons = [
            self.btn_add_point,
            self.btn_add_point_by_coords,
            self.btn_del_point,
            self.btn_edit_point,
        ]
        exchange_buttons = [
            self.btn_export_points,
            self.btn_import_points,
            self.btn_import_measurements,
            self.btn_show_last_import,
            self.btn_assistant,
        ]
        map_buttons = [
            self.btn_download_map,
            self.btn_download_visible,
            self.btn_offline_stats,
            self.btn_delete_area,
            self.btn_clear_browsing_cache,
            self.btn_settings,
        ]

        def button_style(background, hover, text="#ffffff", border=None):
            border = border or background
            return f"""
QPushButton {{
    padding: 8px 12px;
    background: {background};
    color: {text};
    border: 1px solid {border};
    border-radius: 6px;
    font-weight: bold;
}}
QPushButton:hover {{
    background-color: {hover};
}}
QPushButton:pressed {{
    background-color: {hover};
}}
"""

        primary_style = button_style("#2563eb", "#1d4ed8")
        danger_style = button_style("#dc2626", "#b91c1c")
        secondary_style = button_style("#f8fafc", "#eef2ff", "#1f2937", "#d8e0ea")

        for btn in point_buttons + exchange_buttons + map_buttons:
            btn.setMinimumHeight(35)
            btn.setMinimumWidth(150)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(primary_style)

        self.btn_del_point.setStyleSheet(danger_style)
        self.btn_delete_area.setStyleSheet(danger_style)
        for btn in map_buttons:
            if btn is not self.btn_delete_area:
                btn.setStyleSheet(secondary_style)

        section_label_style = """
QLabel {
    color: #475569;
    font-weight: 700;
    padding: 2px 0 0 2px;
}
"""
        point_label = QLabel("Точки")
        point_label.setStyleSheet(section_label_style)
        exchange_label = QLabel("Импорт и экспорт")
        exchange_label.setStyleSheet(section_label_style)
        map_label = QLabel("Карта · Онлайн-просмотр без скачивания · Временный кэш до 200 МБ")
        map_label.setStyleSheet(section_label_style)

        for btn in point_buttons:
            point_tools_layout.addWidget(btn)
        point_tools_layout.addStretch()

        for btn in exchange_buttons:
            exchange_tools_layout.addWidget(btn)
        exchange_tools_layout.addStretch()

        for btn in map_buttons:
            map_tools_layout.addWidget(btn)
        map_tools_layout.addStretch()

        toolbar_layout.addWidget(point_label)
        toolbar_layout.addLayout(point_tools_layout)
        toolbar_layout.addWidget(exchange_label)
        toolbar_layout.addLayout(exchange_tools_layout)
        toolbar_layout.addWidget(map_label)
        toolbar_layout.addLayout(map_tools_layout)
        layout.addWidget(toolbar)

    def open_assistant(self, checked=False, *, attachments=None):
        dialog = AssistantDialog(self.data_manager.api, self, history_path=self.data_manager.data_path / "assistant_history.json")
        dialog.points_added.connect(self._accept_assistant_points)
        if attachments:
            dialog.set_attachments(attachments)
        dialog.exec_()
        dialog.deleteLater()

    def open_settings(self):
        if self.point_dialog_open or (self.download_thread and self.download_thread.isRunning()):
            QMessageBox.information(self, "Настройки карты", "Завершите редактирование точки или загрузку карты перед изменением настроек.")
            return
        self.logout()

    def _accept_assistant_points(self, points):
        merged = {point["id"]: point for point in self.data_manager.current_data}
        merged.update({point["id"]: point for point in points})
        self.data_manager.current_data = list(merged.values())
        self.points = self.data_manager.current_data
        self.last_imported_point_ids = [point["id"] for point in points]
        self.map_view.page().runJavaScript("updatePoints(" + json.dumps(self.points, ensure_ascii=False) + ");")
        self.statusBar().showMessage(f"ИИ-помощник: сохранено {len(points)} точек")

    def remove_selected_points(self):
        self.map_view.page().runJavaScript("removeSelectedPoints();")

    def request_point_edit(self):
        script = """
            (function() {
                if (typeof getSelectedMarkerIds === 'function') {
                    return JSON.stringify(getSelectedMarkerIds());
                }
                return '[]';
            })();
        """

        def handle_selection(result):
            try:
                selection = json.loads(result) if result else []
            except json.JSONDecodeError:
                selection = []

            if not selection:
                QMessageBox.information(self, "Редактирование", "Выберите точку для изменения")
                return

            if len(selection) > 1:
                QMessageBox.information(
                    self, "Редактирование", "Выберите только одну точку для изменения"
                )
                return

            self.edit_point(selection[0])

        self.map_view.page().runJavaScript(script, handle_selection)

    def export_points(self):
        default_path = str(Path.home() / "points_export.zip")
        file_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Экспорт данных",
            default_path,
            (
                "GDDF — архив с точками и файлами (*.zip *.rar);;"
                "Старый формат — data.db и файлы (*.zip *.rar);;"
                "Geo Drilling Data Format - только точки (*.gddf);;"
                "Все файлы (*)"
            ),
        )

        if not file_path:
            return

        export_path = Path(file_path)
        suffix = export_path.suffix.lower()
        legacy = "data.db" in selected_filter
        if "только точки" in selected_filter:
            export_path = export_path.with_suffix(".gddf")
        elif legacy or "архив" in selected_filter.lower():
            if suffix not in {".zip", ".rar"}:
                export_path = export_path.with_suffix(".zip")
        elif suffix not in {".zip", ".rar", ".gddf"}:
            export_path = export_path.with_suffix(".zip")
        suffix = export_path.suffix.lower()

        try:
            if suffix in {".zip", ".rar"}:
                result = self.data_manager.export_archive(
                    str(export_path), legacy=legacy
                )
                message = (
                    f"Экспортировано точек: {result.get('exported', 0)}\n"
                    f"Добавлено файлов: {result.get('files_exported', 0)}\n"
                    f"Файл: {export_path.name}"
                )
                if result.get("missing_files", 0):
                    message += (
                        "\nНе найдено вложений: "
                        f"{result.get('missing_files', 0)}"
                    )
                status_message = (
                    f"Экспортировано {result.get('exported', 0)} точек и "
                    f"{result.get('files_exported', 0)} файлов в {export_path.name}"
                )
            else:
                exported_count = self.data_manager.export_points(str(export_path))
                message = (
                    f"Экспортировано точек: {exported_count}\n"
                    f"Файл: {export_path.name}"
                )
                status_message = (
                    f"Экспортировано {exported_count} точек в {export_path.name}"
                )
        except ValueError as exc:
            QMessageBox.warning(self, "Экспорт данных", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Экспорт данных",
                f"Не удалось экспортировать данные:\n{exc}",
            )
            return

        QMessageBox.information(self, "Экспорт данных", message)
        self.statusBar().showMessage(status_message)

    def import_points(self):
        file_paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Импорт данных",
            str(Path.home()),
            (
                "Все поддерживаемые (*.zip *.rar *.gddf *.gis *.las *.car);;"
                "Файлы замеров (*.gis *.las *.car);;"
                "Архив с точками и файлами (*.zip *.rar);;"
                "Geo Drilling Data Format (*.gddf);;"
                "Все файлы (*)"
            ),
        )

        if not file_paths:
            return

        measurement_paths = [
            path for path in file_paths if is_supported_measurement_file(path)
        ]
        if measurement_paths:
            if len(measurement_paths) != len(file_paths):
                QMessageBox.warning(
                    self,
                    "Импорт данных",
                    "Выберите либо один архив/GDDF, либо один или несколько файлов замеров.",
                )
                return

            self._import_measurement_files(measurement_paths)
            return

        if len(file_paths) > 1:
            QMessageBox.warning(
                self,
                "Импорт данных",
                "Для GDDF/ZIP/RAR выберите один файл. Несколько файлов поддержаны для замеров.",
            )
            return

        file_path = file_paths[0]
        try:
            result = self.data_manager.import_points(file_path)
        except ValueError as exc:
            QMessageBox.warning(self, "Импорт данных", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Импорт данных",
                f"Не удалось импортировать данные:\n{exc}",
            )
            return

        self.points = self.data_manager.current_data
        imported_points = result.get("points", [])
        if imported_points:
            self._add_imported_points_to_map(imported_points)

        imported = result.get("imported", 0)
        skipped = result.get("skipped", 0)
        invalid = result.get("invalid", 0)
        files_imported = result.get("files_imported", 0)
        missing_files = result.get("missing_files", 0)
        message = (
            f"Импортировано точек: {imported}\n"
            f"Пропущено существующих или повторяющихся точек: {skipped}"
        )
        if files_imported or missing_files:
            message += f"\nИмпортировано файлов: {files_imported}"
        if missing_files:
            message += f"\nНе найдено файлов в архиве: {missing_files}"
        if invalid:
            message += f"\nНекорректных записей: {invalid}"

        QMessageBox.information(self, "Импорт данных", message)
        self.statusBar().showMessage(
            f"Импортировано {imported} точек и {files_imported} файлов, пропущено {skipped}"
        )

    def import_measurement_files_dialog(self):
        file_paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Импорт файлов замеров",
            str(Path.home()),
            "Файлы замеров (*.gis *.las *.car);;Все файлы (*)",
        )

        if file_paths:
            self._import_measurement_files(file_paths)

    def _import_measurement_files(self, file_paths):
        # The assistant presents an AI proposal and requires explicit confirmation.
        self.open_assistant(attachments=list(file_paths))

    def _add_imported_points_to_map(self, imported_points):
        points_json = json.dumps(imported_points, ensure_ascii=False)
        ids = [point.get("id") for point in imported_points if point.get("id")]
        ids_json = json.dumps(ids, ensure_ascii=False)
        self.last_imported_point_ids = ids
        self.map_view.page().runJavaScript(
            f"""
            if (typeof enqueueMarkers === 'function') {{
                enqueueMarkers({points_json});
            }}
            if (typeof showImportedPoints === 'function') {{
                showImportedPoints({ids_json});
            }}
            """
        )

    def _current_map_center(self):
        if self.current_bounds:
            north = float(self.current_bounds.get("north", 59.93))
            south = float(self.current_bounds.get("south", 59.93))
            east = float(self.current_bounds.get("east", 30.34))
            west = float(self.current_bounds.get("west", 30.34))
            return (north + south) / 2, (east + west) / 2

        return 59.93, 30.34

    def show_last_imported_points(self):
        if not self.last_imported_point_ids:
            QMessageBox.information(
                self,
                "Показать импорт",
                "В текущем сеансе еще нет импортированных точек.",
            )
            return

        ids_json = json.dumps(self.last_imported_point_ids, ensure_ascii=False)
        self.map_view.page().runJavaScript(
            f"""
            if (typeof showImportedPoints === 'function') {{
                showImportedPoints({ids_json});
            }}
            """
        )

    def setup_web_channel(self):
        self.bridge = Bridge(self)
        self.channel = QWebChannel()
        self.channel.registerObject("bridge", self.bridge)
        self.map_view.page().setWebChannel(self.channel)
        self.map_view.loadFinished.connect(self._ensure_js_channel)
        self.map_view.loadFinished.connect(self.on_map_loaded)

    def load_map_html(self):
        try:
            html_template = self.read_file("map_template.html")
            if not html_template:
                QMessageBox.critical(self, "Ошибка", "Не удалось загрузить шаблон карты")
                return

            points_json = script_json(self.points)
            html_content = html_template.replace(
                "/* {{POINTS_DATA}} */", f"var initialMarkerData = {points_json};"
            )
            html_content = html_content.replace(
                "/* {{ONLINE_BASEMAP}} */",
                f"window.onlineBasemap = {script_json(self.online_basemap)}; var offlineVectorAvailable = {json.dumps(bool(self.tile_manager.packages))};",
            )

            base_url = QUrl.fromLocalFile(str(Path(RESOURCES_DIR).resolve()) + "/")
            self.map_view.setHtml(html_content, base_url)

        except Exception as exc:
            print(f"Ошибка загрузки карты: {exc}")
            QMessageBox.critical(self, "Ошибка", f"Не удалось загрузить карту: {exc}")

    def read_file(self, filename):
        try:
            file_path = Path(RESOURCES_DIR) / filename
            with open(file_path, "r", encoding="utf-8") as handle:
                return handle.read()
        except Exception as exc:
            print(f"Ошибка чтения файла {filename}: {exc}")
            return None

    def on_map_loaded(self):
        self.map_view.page().runJavaScript("initPoints();")

    def _ensure_js_channel(self):
        """Guarantee the JS side sees the registered bridge after each load."""

        script = """
            if (typeof window.ensureWebChannel === 'function') {
                window.ensureWebChannel();
            }
        """
        self.map_view.page().runJavaScript(script)

    def get_current_map_bounds(self):
        return self.current_bounds

    def get_current_zoom(self):
        return self.current_zoom

    def _set_add_point_button_active(self, active: bool) -> None:
        background = "#1d4ed8" if active else "#2563eb"
        hover = "#1e40af" if active else "#1d4ed8"
        self.btn_add_point.setStyleSheet(
            f"""
            QPushButton {{
                padding: 8px 12px;
                background: {background};
                color: white;
                border: 1px solid {background};
                border-radius: 6px;
                font-weight: bold;
                width: 100%;
            }}
            QPushButton:hover {{
                background-color: {hover};
            }}
            QPushButton:pressed {{
                background-color: {hover};
            }}
        """
        )

    def enable_add_point_mode(self):
        if not self.point_mode:
            self.statusBar().showMessage("Режим добавления: кликните на карту")
            self.point_mode = True
            self.map_view.page().runJavaScript("enableClickHandler();")
            self._set_add_point_button_active(True)
        else:
            self.cancel_point_addition("Отмена режима добавления точки")

    def add_point(self, lat, lng):
        if not self.point_mode:
            return

        if self.point_dialog_open:
            self.statusBar().showMessage("Сначала сохраните или закройте текущую форму точки")
            return

        self._open_point_dialog(lat, lng, via_map_click=True)

    def add_point_from_double_click(self, lat, lng):
        if not self.point_dialog_open:
            self._open_point_dialog(lat, lng, via_map_click=True)

    def edit_point(self, point_id):
        point = next((p for p in self.points if p.get("id") == point_id), None)
        if not point:
            QMessageBox.warning(self, "Редактирование", "Точка не найдена")
            return

        self.edit_dialog = DialogWindow(self, point)
        self.edit_dialog.dataSubmitted.connect(
            lambda data, pid=point_id: self.process_point_edit(pid, data)
        )
        self.edit_dialog.show()

    def process_point_data(self, lat, lng, data):
        new_point = {
            "lat": lat,
            "lng": lng,
            "name": data.get("name"),
            "deep": data.get("deep"),
            "filters": data.get("filters"),
            "debit": data.get("debit"),
            "comments": data.get("comments"),
            "color": data.get("color", "#4361ee"),
            "fileNames": data.get("fileNames", []),
            "fileName": data.get("fileNames", [""])[0] if data.get("fileNames") else "",
        }

        try:
            point_id = self.data_manager.add_point(new_point)
        except (ApiError, ValueError) as exc:
            QMessageBox.warning(self, "Сохранение точки", str(exc))
            return
        new_point["id"] = point_id

        js_code = f"""
        addMarker(
            {lat},
            {lng},
            {json.dumps(new_point['name'])},
            {json.dumps(point_id)},
            {json.dumps(new_point['deep'])},
            {json.dumps(new_point['filters'])},
            {json.dumps(new_point['debit'])},
            {json.dumps(new_point['comments'])},
            {json.dumps(new_point['color'])},
            {json.dumps(new_point['fileName'])},
            {json.dumps(new_point['fileNames'])}
        );
        """
        self.map_view.page().runJavaScript(js_code)
        if self.point_mode:
            self.statusBar().showMessage(
                f"Добавлена точка: {new_point['name']}. Кликните на карту для следующей точки"
            )
        else:
            self.statusBar().showMessage(
                f"Добавлена точка: {new_point['name']} с {len(new_point['fileNames'])} файлами"
            )
        self.point_dialog_was_saved = True
        self.points = self.data_manager.current_data
        if hasattr(self, "dialog_window"):
            self.dialog_window.close()

    def focus_map_on(self, lat, lng):
        js_code = f"focusOnCoordinates({lat}, {lng});"
        self.map_view.page().runJavaScript(js_code)

    def _open_point_dialog(self, lat, lng, via_map_click=False):
        if self.point_dialog_open:
            return

        self.point_dialog_was_saved = False
        self.point_dialog_open = True
        self.dialog_window = DialogWindow(self)
        self.dialog_window.dataSubmitted.connect(
            lambda data: self.process_point_data(lat, lng, data)
        )

        self.dialog_window.closed.connect(
            lambda: self.on_point_dialog_closed(via_map_click)
        )

        self.dialog_window.show()
        self.focus_map_on(lat, lng)

    def on_point_dialog_closed(self, via_map_click: bool):
        self.point_dialog_open = False
        if getattr(self, "point_dialog_was_saved", False):
            return

        if via_map_click:
            self.cancel_point_addition()
        else:
            self.statusBar().showMessage("Форма добавления закрыта")

    def process_point_edit(self, point_id, data):
        point = next((p for p in self.points if p.get("id") == point_id), None)
        if not point:
            QMessageBox.warning(self, "Редактирование", "Точка не найдена")
            return

        combined_files = (
            (data.get("existingFileNames") or point.get("fileNames") or [])
            + data.get("fileNames", [])
        )

        updated_point = {
            **point,
            "name": data.get("name", point.get("name")),
            "deep": data.get("deep", point.get("deep")),
            "filters": data.get("filters", point.get("filters")),
            "debit": data.get("debit", point.get("debit")),
            "comments": data.get("comments", point.get("comments")),
            "color": data.get("color", point.get("color", "#4361ee")),
            "fileNames": combined_files,
        }
        updated_point["fileName"] = (
            updated_point.get("fileNames", [""])[0] if updated_point.get("fileNames") else ""
        )

        try:
            updated = self.data_manager.update_point(point_id, updated_point)
        except (ApiError, ValueError) as exc:
            QMessageBox.warning(self, "Редактирование точки", str(exc))
            return
        if updated:
            self.points = self.data_manager.current_data
            saved_point = next((p for p in self.points if p.get("id") == point_id), updated_point)

            js_code = f"updateMarkerData({json.dumps(saved_point, ensure_ascii=False)});"
            self.map_view.page().runJavaScript(js_code)
            self.statusBar().showMessage(
                f"Данные точки '{saved_point.get('name')}' обновлены"
            )
            if hasattr(self, "edit_dialog"):
                self.edit_dialog.close()
        else:
            QMessageBox.warning(self, "Редактирование", "Не удалось обновить точку")

    def cancel_point_addition(self, message="Добавление точки отменено"):
        self.statusBar().showMessage(message)
        self.point_mode = False
        self.map_view.page().runJavaScript("disableClickHandler();")
        self._set_add_point_button_active(False)

    def prompt_coordinates(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Добавить точку по координатам")
        dialog.setFixedSize(360, 220)

        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Введите широту и долготу точки:"))

        updating_values = {"active": False}

        def apply_coord_values(lat_value: float, lng_value: float) -> None:
            if updating_values["active"]:
                return

            updating_values["active"] = True
            lat_input.setText(f"{lat_value}")
            lng_input.setText(f"{lng_value}")
            updating_values["active"] = False

        def handle_combined_input(text: str) -> bool:
            coords = self._parse_coord_pair(text)
            if coords is None:
                return False

            lat_value, lng_value = coords
            apply_coord_values(lat_value, lng_value)
            return True

        class _CoordLineEdit(QLineEdit):
            def __init__(self, on_paste, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._on_paste = on_paste

            def insertFromMimeData(self, source):
                if source and self._on_paste(source.text()):
                    return
                super().insertFromMimeData(source)

        lat_input = _CoordLineEdit(handle_combined_input, dialog)
        lat_input.setPlaceholderText("Широта, например 59.9386")

        lng_input = _CoordLineEdit(handle_combined_input, dialog)
        lng_input.setPlaceholderText("Долгота, например 30.3141")

        lat_input.textEdited.connect(handle_combined_input)
        lng_input.textEdited.connect(handle_combined_input)

        coords_layout = QGridLayout()
        coords_layout.addWidget(QLabel("Широта"), 0, 0)
        coords_layout.addWidget(lat_input, 0, 1)
        coords_layout.addWidget(QLabel("Долгота"), 1, 0)
        coords_layout.addWidget(lng_input, 1, 1)

        layout.addLayout(coords_layout)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)
        def handle_accept():
            lat_text = lat_input.text().replace(",", ".").strip()
            lng_text = lng_input.text().replace(",", ".").strip()

            try:
                lat_value = float(lat_text)
                lng_value = float(lng_text)
            except ValueError:
                QMessageBox.warning(self, "Неверные данные", "Введите корректные числовые координаты")
                return

            if not (-90.0 <= lat_value <= 90.0 and -180.0 <= lng_value <= 180.0):
                QMessageBox.warning(
                    self,
                    "Неверные координаты",
                    "Широта должна быть в диапазоне [-90; 90], долгота — [-180; 180]",
                )
                return

            dialog.accept()
            self.statusBar().showMessage(
                f"Добавление точки по координатам: {lat_value:.6f}, {lng_value:.6f}"
            )
            self._open_point_dialog(lat_value, lng_value)

        buttons.accepted.connect(handle_accept)
        buttons.rejected.connect(dialog.reject)

        dialog.exec_()

    @staticmethod
    def _parse_coord_pair(text: str) -> tuple[float, float] | None:
        numbers = re.findall(r"[-+]?\d+(?:[\.,]\d+)?", text or "")
        if len(numbers) < 2:
            return None

        try:
            lat_value = float(numbers[0].replace(",", "."))
            lng_value = float(numbers[1].replace(",", "."))
        except ValueError:
            return None

        return lat_value, lng_value

    def remove_point(self, point_id):
        point = next((p for p in self.points if p.get("id") == point_id), None)
        if point:
            file_count = len(point.get("fileNames", []))
            file_text = f" с {file_count} файлами" if file_count > 0 else ""

            first_reply = QMessageBox.question(
                self,
                "Подтверждение",
                f"Вы действительно хотите удалить точку '{point['name']}'{file_text}?",
                QMessageBox.Yes | QMessageBox.No,
            )

            if first_reply != QMessageBox.Yes:
                return

            second_reply = QMessageBox.question(
                self,
                "Подтверждение удаления",
                "Это действие необратимо. Удалить точку окончательно?",
                QMessageBox.Yes | QMessageBox.No,
            )

            if second_reply == QMessageBox.Yes:
                try:
                    self.data_manager.remove_point(point_id)
                except ApiError as exc:
                    QMessageBox.warning(self, "Удаление точки", str(exc))
                    return
                self.map_view.page().runJavaScript(f"removeMarker({json.dumps(point_id)});")
                self.statusBar().showMessage(f"Точка '{point['name']}' удалена")

    def clear_map(self):
        reply = QMessageBox.question(
            self,
            "Подтверждение",
            "Вы действительно хотите очистить карту и удалить все точки?",
            QMessageBox.Yes | QMessageBox.No,
        )

        if reply == QMessageBox.Yes:
            try:
                self.data_manager.clear_all_points()
            except ApiError as exc:
                QMessageBox.warning(self, "Очистка карты", str(exc))
                return
            self.map_view.page().runJavaScript("clearMarkers();")
            self.statusBar().showMessage("Все точки удалены")
            self.point_mode = False
            self.map_view.page().runJavaScript("disableClickHandler();")
            self._set_add_point_button_active(False)

    def update_color(self, points_data):
        try:
            color_updates = {}
            for point in points_data:
                point_id = point.get("id")
                if point_id:
                    color_updates[point_id] = point.get("color", "#4361ee")

            updated_count = self.data_manager.update_point_colors(color_updates)
            self.points = self.data_manager.current_data

            self.statusBar().showMessage(f"Обновлено цветов маркеров: {updated_count}")
        except Exception as exc:
            print(f"Ошибка при обновлении цветов: {exc}")
            self.statusBar().showMessage("Ошибка при обновлении цветов маркеров")

    def download_offline_map(self):
        self.download_visible_area()

    def download_visible_area(self):
        js_code = """
        var bounds = map.getBounds();
        var zoom = map.getZoom();
        JSON.stringify({
            north: bounds.getNorth(),
            south: bounds.getSouth(),
            east: bounds.getEast(),
            west: bounds.getWest(),
            zoom: zoom
        });
        """

        def handle_bounds(result):
            try:
                bounds_data = json.loads(result)
                bounds = [
                    bounds_data["south"],
                    bounds_data["west"],
                    bounds_data["north"],
                    bounds_data["east"],
                ]
                current_zoom = bounds_data["zoom"]
                self.show_visible_area_dialog(bounds, current_zoom)

            except Exception as exc:
                print(f"Ошибка получения границ карты: {exc}")
                QMessageBox.warning(self, "Ошибка", "Не удалось получить границы карты")

        self.map_view.page().runJavaScript(js_code, handle_bounds)

    def show_visible_area_dialog(self, bounds, current_zoom):
        self.show_download_dialog(bounds, "Моя область")

    def show_download_dialog(self, bounds, default_name):
        name, ok = QInputDialog.getText(self, "Скачать карту на устройство", "Название области (улицы, здания и подписи сохранятся для работы без интернета):", text=default_name)
        if ok and name.strip():
            self.start_download(bounds, list(range(15)), name.strip(), True)

    def start_download(self, bounds, zoom_levels, name, is_visible_area):
        if self.download_thread and self.download_thread.isRunning():
            QMessageBox.information(self, "Загрузка карты", "Дождитесь завершения текущей загрузки.")
            return

        progress_dialog = QDialog(self)
        if is_visible_area:
            progress_dialog.setWindowTitle("Загрузка видимой области Карта")
        else:
            progress_dialog.setWindowTitle("Загрузка офлайн-карты Карта")

        progress_dialog.setFixedSize(400, 150)
        progress_layout = QVBoxLayout(progress_dialog)

        if is_visible_area:
            progress_label = QLabel(
                f"Загрузка видимой области ({len(zoom_levels)} zoom слоев)..."
            )
        else:
            progress_label = QLabel(
                f"Загрузка тайлов Карта ({len(zoom_levels)} zoom слоев)..."
            )
        progress_layout.addWidget(progress_label)

        progress_bar = QProgressBar()
        progress_bar.setRange(0, 100)
        progress_layout.addWidget(progress_bar)

        progress_text = QLabel("Подготовка к загрузке...")
        progress_layout.addWidget(progress_text)

        cancel_btn = QPushButton("Отмена")
        cancel_btn.clicked.connect(lambda: self.cancel_download(progress_dialog))
        progress_layout.addWidget(cancel_btn)

        progress_dialog.show()

        self.download_thread = DownloadThread(
            self.tile_manager, bounds, zoom_levels, name, is_visible_area
        )
        self.download_thread.progress.connect(
            lambda current, total: self.on_download_progress(
                current, total, progress_bar, progress_text
            )
        )
        self.download_thread.finished.connect(
            lambda count: self.on_download_finished(
                count, progress_dialog, is_visible_area, zoom_levels
            )
        )
        self.download_thread.failed.connect(
            lambda message: self.on_download_failed(message, progress_dialog)
        )
        self.download_thread.start()

    def on_download_failed(self, message, progress_dialog):
        progress_dialog.close()
        QMessageBox.warning(self, "Ошибка загрузки карты", message)

    def cancel_download(self, progress_dialog):
        if self.download_thread and self.download_thread.isRunning():
            self.download_thread.stop()
            self.download_thread.wait(1000)
        progress_dialog.close()
        self.statusBar().showMessage("Загрузка отменена")

    def on_download_progress(self, current, total, progress_bar, progress_label):
        if total > 0:
            progress = int((current / total) * 100)
            progress_bar.setValue(progress)
            progress_label.setText(f"Загружено: {current} из {total} тайлов ({progress}%)")

    def on_download_finished(self, tiles_downloaded, progress_dialog, is_visible_area, zoom_levels):
        progress_dialog.close()

        if tiles_downloaded > 0:
            self.map_view.page().runJavaScript("offlineVectorAvailable = true; refreshSavedMapLayer();")
            if is_visible_area:
                message = (
                    f"Загружено {tiles_downloaded} тайлов видимой области "
                    f"({len(zoom_levels)} zoom слоев)"
                )
            else:
                message = (
                    f"Загружено {tiles_downloaded} тайлов Карта "
                    f"({len(zoom_levels)} zoom слоев)"
                )

            QMessageBox.information(self, "Загрузка завершена", message)
            self.statusBar().showMessage(message)
        else:
            QMessageBox.information(
                self,
                "Загрузка завершена",
                "Все тайлы уже загружены в кэш",
            )

    def show_offline_stats(self):
        stats = self.tile_manager.get_stats()
        if not stats["tilesets"]:
            QMessageBox.information(self, "Скачанные карты", "Нет скачанных областей. Приблизьте нужный участок и нажмите «Скачать офлайн-карту».")
            return
        name, ok = QInputDialog.getItem(self, "Карты на устройстве", f"Сохранено областей: {len(stats['tilesets'])}, {stats['total_size_mb']} МБ. Выберите область для просмотра:", sorted(stats["tilesets"]), 0, False)
        if ok and name:
            b = stats["tilesets"][name]["bounds"]
            bounds = json.dumps([[b[0], b[1]], [b[2], b[3]]])
            self.map_view.page().runJavaScript("map.fitBounds(" + bounds + ");")

    def remove_offline_area(self):
        if not self.tile_manager.offline_tilesets:
            QMessageBox.information(self, "Удаление области", "Нет сохраненных областей")
            return

        available_areas = sorted(self.tile_manager.offline_tilesets.keys())
        area_name, ok = QInputDialog.getItem(
            self,
            "Удаление области",
            "Выберите область для удаления из офлайн-кэша:",
            available_areas,
            0,
            False,
        )

        if not ok or not area_name:
            return

        reply = QMessageBox.question(
            self,
            "Подтверждение",
            f"Удалить область '{area_name}' из офлайн-кэша Карта?",
            QMessageBox.Yes | QMessageBox.No,
        )

        if reply != QMessageBox.Yes:
            return

        try:
            result = self.tile_manager.remove_tileset(area_name)
        except ApiError as exc:
            QMessageBox.warning(self, "Удаление области", str(exc))
            return
        if result:
            self.map_view.page().runJavaScript(
                "offlineVectorAvailable = " + json.dumps(bool(self.tile_manager.packages)) + "; refreshSavedMapLayer();"
            )
            removed_tiles, removed_files = result
            QMessageBox.information(
                self,
                "Удаление завершено",
                (
                    f"Область '{area_name}' удалена.\n"
                    f"Удалено записей о тайлах: {removed_tiles}.\n"
                    f"Удалено файлов: {removed_files}."
                ),
            )
            self.statusBar().showMessage(
                f"Область '{area_name}' удалена из офлайн-кэша ({removed_tiles} записей)"
            )
        else:
            QMessageBox.warning(
                self,
                "Ошибка",
                f"Не удалось удалить область '{area_name}'. Она могла быть удалена ранее.",
            )

    def force_offline_mode(self):
        self.current_mode = "offline"
        self.map_view.page().runJavaScript("switchToOfflineLayer(true);")
        self.statusBar().showMessage("Карта - Офлайн режим активирован")

    def force_online_mode(self):
        self.current_mode = "online"
        self.map_view.page().runJavaScript("switchToOnlineLayer();")
        self.statusBar().showMessage(f"{self.online_basemap['name']} - Онлайн режим активирован")

    def clear_browsing_cache(self):
        self.map_view.page().runJavaScript("""
            IntaractOffline.browsingTileCache.clear().then(function() {
                getBridge().browsingCacheCleared(true);
            }).catch(function() { getBridge().browsingCacheCleared(false); });
        """)
