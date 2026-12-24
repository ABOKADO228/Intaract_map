import json
import os
import re
import sys
from pathlib import Path

from PyQt5.QtCore import Qt, QUrl, QTimer, QThread
from PyQt5.QtGui import QIcon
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
    QMenu,
    QToolButton,
    QFrame,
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
from navigation_menu import MenuButton, NavigationPopup


DESKTOP_STYLE = """
    QMainWindow, QDialog { background: #f3f6f3; }
    QWidget { font: 13px 'Segoe UI'; color: #263e34; }
    QFrame#workspaceHeader { background: #ffffff; border-bottom: 1px solid #e1e9e3; }
    QLabel#brandMark { background: transparent; }
    QLabel#brandName { font-size: 17px; font-weight: 600; color: #213e32; }
    QLabel#brandCaption { font-size: 11px; color: #7a8b80; }
    QLabel { background: transparent; }
    QPushButton, QToolButton { background: #ffffff; border: 1px solid #dfe7df; border-radius: 9px; padding: 9px 14px; color: #456352; }
    QPushButton:hover, QToolButton:hover { background: #edf4ee; border-color: #b6cebd; }
    QPushButton:pressed, QToolButton:pressed { background: #e0ede4; }
    QPushButton:focus, QToolButton:focus { border-color: #247663; }
    QPushButton:disabled, QToolButton:disabled { color: #9baa9f; background: #f3f6f3; }
    QPushButton#primary { background: #247663; color: white; border-color: #247663; font-weight: 600; }
    QPushButton#primary:hover { background: #1b6453; }
    QToolButton#primary:checked { background: #174f42; border-color: #174f42; }
    QToolButton::menu-button { border: 0; border-left: 1px solid #5b9989; width: 20px; }
    QToolButton::menu-arrow { image: none; width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 4px solid white; }
    QPushButton::menu-indicator { subcontrol-position: right center; right: 8px; }
    QPushButton#quiet { border: 0; background: transparent; color: #607c6b; }
    QMenu { background: white; border: 1px solid #dfe7df; padding: 6px; }
    QMenu::item { padding: 9px 28px 9px 14px; border-radius: 6px; color: #365443; }
    QMenu::item:selected { background: #eaf3ec; color: #1c604e; }
    QMenu::separator { height: 1px; background: #e8eee8; margin: 5px 8px; }
    QMenu::item:disabled { color: #a4b2a7; }
    QStatusBar { background: #ffffff; border-top: 1px solid #e1e9e3; color: #7a8b80; font-size: 11px; }
    QStatusBar::item { border: 0; }
    QStatusBar QPushButton { border: 0; background: transparent; padding: 5px 12px; font-size: 11px; color: #607c6b; }
    QStatusBar QPushButton:hover { background: #edf4ee; }
    QTabWidget::pane { border: 0; }
    QLineEdit, QComboBox, QSpinBox { background: white; border: 1px solid #dce5dc; border-radius: 8px; padding: 9px 12px; selection-background-color: #cfe6d7; }
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: #247663; }
    QListWidget, QScrollArea { background: white; border: 1px solid #e1e9e1; border-radius: 10px; }
    QListWidget::item { padding: 12px; border-bottom: 1px solid #edf2ed; }
    QListWidget::item:selected { background: #e1eee5; color: #244b36; }
    QGroupBox { border: 1px solid #dfe7df; border-radius: 10px; margin-top: 14px; padding: 16px; }
    QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
    QScrollBar:vertical { width: 8px; background: transparent; }
    QScrollBar::handle:vertical { background: #cedbd0; min-height: 28px; border-radius: 4px; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""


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
        self.active_point_dialog = None
        self.dialog_window = None
        self.edit_dialog = None
        self.last_imported_point_ids = []
        self.relogin = False
        self.logout_worker = None
        self.sync_timer = QTimer(self)
        self.sync_timer.timeout.connect(self.start_sync)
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
        self.refresh_account_access()
        conflicts = len(api.conflicts())
        status = "Подключено к серверу" if api.online else "Нет соединения. Изменения сохранены на устройстве"
        if conflicts:
            status += f" · Конфликты: {conflicts}"
        elif api.pending_count:
            status += f" · К отправке: {api.pending_count}"
        elif api.online:
            status += " · Все изменения сохранены"
        self.sync_button.setText(status)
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
                return f"{point.get('name') or 'Без названия'} · {point['lat']}, {point['lng']} · глубина {point.get('deep') or 'не указана'}" if point else "Точка удалена"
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
            QMessageBox.information(self, "Синхронизация", f"На устройстве сохранено точек: {len(api.list_points())}.\nОжидают отправки: {api.pending_count}.\nИзменения отправляются автоматически при восстановлении связи.\n\n" + api.error)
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
        self.resize(1360, 860)
        self.setMinimumSize(960, 640)
        self.setStyleSheet(DESKTOP_STYLE)
        self.center_window()

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setup_toolbar(layout)

        map_page = QWidget()
        map_layout = QVBoxLayout(map_page)
        map_layout.setContentsMargins(0, 0, 0, 0)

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
        map_layout.addWidget(self.map_view, 1)

        self.statusBar().showMessage("Дважды нажмите на карту, чтобы добавить точку.", 8000)
        remote = getattr(self.data_manager.api, "remote", self.data_manager.api)
        identity = getattr(remote, "identity", None)
        if identity:
            self.tabs = QTabWidget()
            self.tabs.addTab(map_page, "Карта")
            self.users_tab = UsersTab(remote, self)
            self.profile_tab = ProfileTab(remote, self)
            self.server_tab = ServerSettingsTab(remote, self)
            self.tabs.addTab(self.users_tab, "Пользователи")
            self.tabs.addTab(self.profile_tab, "Профиль")
            self.tabs.addTab(self.server_tab, "Настройки сервера")
            for panel in (self.users_tab, self.profile_tab, self.server_tab):
                panel.session_ended.connect(self.end_session)
                panel.identity_changed.connect(self.refresh_account_access)
            self.tabs.tabBar().hide()
            self.tabs.currentChanged.connect(self.account_page_changed)
            layout.addWidget(self.tabs, 1)
            self.normal_menu.addAction("Карта", lambda: self.tabs.setCurrentIndex(0))
            self.normal_menu.addAction("Профиль", lambda: self.tabs.setCurrentWidget(self.profile_tab))
            self.normal_menu.addAction("Точки на карте", self.show_point_search)
            self.normal_menu.addAction("Карты и синхронизация", self.show_maps_menu)
            self.admin_menu = self.normal_menu.addSection("Администрирование")
            self.admin_menu.addAction("Пользователи", lambda: self.tabs.setCurrentWidget(self.users_tab))
            self.admin_menu.addAction("Настройки сервера", lambda: self.tabs.setCurrentWidget(self.server_tab))
            self.normal_menu.addSeparator()
            self.normal_menu.addAction("Выйти / сменить сервер", self.logout)
            self.refresh_account_access()
        else:
            layout.addWidget(map_page, 1)
            self.normal_menu.addAction("Карты и синхронизация", self.show_maps_menu)
            self.normal_menu.addAction("Сменить подключение", self.open_settings)

    def refresh_account_access(self):
        if getattr(self, "users_tab", None) is None:
            return
        remote = getattr(self.data_manager.api, "remote", self.data_manager.api)
        identity = remote.identity or {}
        allowed = identity.get("role") == "admin"
        if not allowed and self.tabs.currentWidget() in (self.users_tab, self.server_tab):
            self.tabs.setCurrentIndex(0)
        self.admin_menu.setVisible(allowed)
        self.tabs.setTabVisible(1, allowed)
        self.tabs.setTabVisible(3, allowed)
        self.workspace_menu_button.setText("Меню")
        account_name = "Администратор" if identity.get("internal") else identity.get("login", "")
        self.workspace_menu_button.setToolTip("Учётная запись: " + account_name)
        self.normal_menu.set_active(self.tabs.tabText(self.tabs.currentIndex()))
        if self.normal_menu.isVisible():
            self.normal_menu.place()

    def account_page_changed(self, index):
        self.normal_menu.set_active(self.tabs.tabText(index))
        if index == self.tabs.indexOf(self.users_tab):
            self.users_tab.load_users()
        elif index == 0:
            self.map_view.page().runJavaScript("updateMapSize();")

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
                    depth = point.get("deep")
                    depth_text = f"Глубина: {depth} м" if depth not in (None, "") else "Глубина не указана"
                    item = QListWidgetItem(f"{point.get('name') or 'Без названия'}\n{point['lat']}, {point['lng']} · {depth_text}")
                    item.setData(Qt.UserRole, point); rows.addItem(item)
            count.setText(f"Найдено: {rows.count()} из {len(points)}")
        def select(edit=False):
            item = rows.currentItem()
            if item is None: return
            point = item.data(Qt.UserRole); dialog.accept()
            if hasattr(self, "tabs"): self.tabs.setCurrentIndex(0)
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
        layout.addWidget(QLabel(f"Точек: {len(self.points)} · Ожидают отправки: {getattr(api, 'pending_count', 0)}"))
        for title, action in [("Синхронизация и конфликты", self.show_sync_status), ("Скачанные карты", self.show_offline_stats), ("Скачать видимую область", self.download_visible_area), ("Удалить скачанную область…", self.remove_offline_area), ("Очистить временный кэш", self.clear_browsing_cache)]:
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
        header = QFrame()
        header.setObjectName("workspaceHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(22, 14, 22, 14)
        header_layout.setSpacing(10)
        mark = QLabel()
        mark.setObjectName("brandMark")
        mark.setAlignment(Qt.AlignCenter)
        mark.setFixedSize(44, 44)
        mark.setPixmap(QIcon(str(Path(RESOURCES_DIR) / "assets" / "ico.ico")).pixmap(44, 44))
        header_layout.addWidget(mark)
        brand = QVBoxLayout()
        brand.setSpacing(1)
        name = QLabel("Intaract Map")
        name.setObjectName("brandName")
        caption = QLabel("Рабочее пространство")
        caption.setObjectName("brandCaption")
        brand.addWidget(name)
        brand.addWidget(caption)
        header_layout.addLayout(brand)
        header_layout.addStretch()

        self.btn_add_point = QPushButton()
        self.btn_add_point.setObjectName("primary")
        self.btn_add_point.setText("Добавить точку")
        self.btn_add_point.clicked.connect(self.prompt_coordinates)
        self.btn_add_point.setToolTip("Введите координаты точки. Для добавления на карте дважды нажмите в нужном месте.")
        header_layout.addWidget(self.btn_add_point)

        self.btn_assistant = QPushButton("Помощник ИИ")
        self.btn_assistant.clicked.connect(self.open_assistant)
        header_layout.addWidget(self.btn_assistant)

        data_button = MenuButton("Данные")
        data_button.setStyleSheet("QPushButton { padding-right: 28px; }")
        data_menu = NavigationPopup(self, data_button, "Данные")
        self.data_menu, self.data_menu_button = data_menu, data_button
        data_menu.addAction("Импорт точек и архивов…", self.import_points)
        data_menu.addAction("Импорт замеров через ИИ…", self.import_measurement_files_dialog)
        data_menu.addAction("Показать последний импорт", self.show_last_imported_points)
        data_menu.addSeparator()
        data_menu.addAction("Экспорт данных…", self.export_points)
        data_menu.addSeparator()
        data_menu.addAction("Изменить выбранную точку…", self.request_point_edit)
        data_menu.addAction("Удалить выбранные точки…", self.remove_selected_points)
        header_layout.addWidget(data_button)

        self.workspace_menu_button = MenuButton("Меню")
        self.workspace_menu_button.setObjectName("quiet")
        self.workspace_menu_button.setMaximumWidth(220)
        self.workspace_menu_button.setStyleSheet("QPushButton { padding-right: 28px; }")
        self.normal_menu = NavigationPopup(self, self.workspace_menu_button, "Рабочее пространство")
        header_layout.addWidget(self.workspace_menu_button)
        for button in (self.btn_add_point, self.btn_assistant, data_button, self.workspace_menu_button):
            button.setCursor(Qt.PointingHandCursor)
            button.setMinimumHeight(38)
        layout.addWidget(header)

    def open_assistant(self, checked=False, *, attachments=None):
        dialog = AssistantDialog(self.data_manager.api, self, history_path=self.data_manager.data_path / "assistant_history.json")
        dialog.points_added.connect(self._accept_assistant_points)
        dialog.points_focused.connect(self._focus_assistant_points)
        dialog.map_changed.connect(self._refresh_after_assistant_actions)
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

    def _focus_assistant_points(self, ids):
        clean_ids = [str(point_id) for point_id in (ids or []) if point_id]
        if not clean_ids:
            return
        self.last_imported_point_ids = clean_ids
        ids_json = json.dumps(clean_ids, ensure_ascii=False)
        self.map_view.page().runJavaScript(
            f"if (typeof showImportedPoints === 'function') {{ showImportedPoints({ids_json}); }}"
        )
        self.statusBar().showMessage(f"ИИ-помощник: показано точек на карте — {len(clean_ids)}")

    def _refresh_after_assistant_actions(self, focus_ids):
        self.points = self.data_manager.load_data()
        self.map_view.page().runJavaScript("updatePoints(" + json.dumps(self.points, ensure_ascii=False) + ");")
        if focus_ids:
            self._focus_assistant_points(focus_ids)
        else:
            self.statusBar().showMessage("ИИ-помощник: карта обновлена")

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
                "GDDF: архив с точками и файлами (*.zip *.rar);;"
                "Старый формат: data.db и файлы (*.zip *.rar);;"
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
                "Все поддерживаемые (*.zip *.rar *.gddf *.car);;"
                "Файлы замеров (*.car);;"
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
            "Файлы замеров (*.car);;Все файлы (*)",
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
        self.btn_add_point.setChecked(active)
        self.btn_add_point.setText("Отменить добавление" if active else "Добавить точку")

    def enable_add_point_mode(self):
        if hasattr(self, "tabs"):
            self.tabs.setCurrentIndex(0)
        if not self.point_mode:
            self.statusBar().showMessage("Нажмите на карту, чтобы добавить точку.")
            self.point_mode = True
            self.map_view.page().runJavaScript("enableClickHandler();")
            self._set_add_point_button_active(True)
        else:
            self.cancel_point_addition("Отмена режима добавления точки")

    def add_point(self, lat, lng):
        if not self.point_mode:
            return

        if self.focus_point_dialog():
            return

        self._open_point_dialog(lat, lng, via_map_click=True)

    def add_point_from_double_click(self, lat, lng):
        self._open_point_dialog(lat, lng, via_map_click=True)

    def focus_point_dialog(self):
        if self.active_point_dialog is None:
            return False
        if self.active_point_dialog.isMinimized():
            self.active_point_dialog.showNormal()
        self.active_point_dialog.raise_()
        self.active_point_dialog.activateWindow()
        return True

    def track_point_dialog(self, dialog):
        self.active_point_dialog = dialog
        self.point_dialog_open = True
        dialog.closed.connect(lambda: self.release_point_dialog(dialog))

    def release_point_dialog(self, dialog):
        if self.active_point_dialog is dialog:
            self.active_point_dialog = None
            self.point_dialog_open = False
        if self.dialog_window is dialog:
            self.dialog_window = None
        if self.edit_dialog is dialog:
            self.edit_dialog = None

    def edit_point(self, point_id):
        if self.focus_point_dialog():
            return
        point = next((p for p in self.points if p.get("id") == point_id), None)
        if not point:
            QMessageBox.warning(self, "Редактирование", "Точка не найдена")
            return

        self.edit_dialog = DialogWindow(self, point)
        self.track_point_dialog(self.edit_dialog)
        self.edit_dialog.dataSubmitted.connect(
            lambda data, pid=point_id: self.process_point_edit(pid, data)
        )
        self.edit_dialog.show()

    def process_point_data(self, lat, lng, data):
        lat, lng = data.get('lat', lat), data.get('lng', lng)
        try:
            lat, lng = float(lat), float(lng)
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                raise ValueError()
        except (ValueError, TypeError):
            QMessageBox.warning(self, 'Координаты', 'Проверьте координаты WGS84.')
            return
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
                f"Добавлена точка: {new_point['name']}. Нажмите на карту, чтобы добавить следующую точку."
            )
        else:
            self.statusBar().showMessage(
                f"Добавлена точка: {new_point['name']} с {len(new_point['fileNames'])} файлами"
            )
        self.point_dialog_was_saved = True
        self.points = self.data_manager.current_data
        if self.dialog_window is not None:
            self.dialog_window.clear_draft()
            self.dialog_window.close()

    def focus_map_on(self, lat, lng):
        js_code = f"focusOnCoordinates({lat}, {lng});"
        self.map_view.page().runJavaScript(js_code)

    def _open_point_dialog(self, lat, lng, via_map_click=False):
        if self.focus_point_dialog():
            return

        self.point_dialog_was_saved = False
        self.dialog_window = DialogWindow(self, coordinates=(lat, lng))
        self.track_point_dialog(self.dialog_window)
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
            (data.get("existingFileNames", point.get("fileNames")) or [])
            + data.get("fileNames", [])
        )

        updated_point = {
            **point,
            "lat": data.get("lat", point['lat']),
            "lng": data.get("lng", point['lng']),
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
            updated_point['lat'], updated_point['lng'] = float(updated_point['lat']), float(updated_point['lng'])
            if not (-90 <= updated_point['lat'] <= 90 and -180 <= updated_point['lng'] <= 180):
                raise ValueError()
        except (ValueError, TypeError):
            QMessageBox.warning(self, 'Координаты', 'Проверьте координаты WGS84.')
            return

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
            if self.edit_dialog is not None:
                self.edit_dialog.clear_draft()
                self.edit_dialog.close()
        else:
            QMessageBox.warning(self, "Редактирование", "Не удалось обновить точку")

    def cancel_point_addition(self, message="Добавление точки отменено"):
        self.statusBar().showMessage(message)
        self.point_mode = False
        self.map_view.page().runJavaScript("disableClickHandler();")
        self._set_add_point_button_active(False)

    def prompt_coordinates(self):
        if self.focus_point_dialog():
            return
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
                    "Укажите широту от -90 до 90 и долготу от -180 до 180.",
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
            progress_dialog.setWindowTitle("Загрузка выбранной области")
        else:
            progress_dialog.setWindowTitle("Сохранение карты на устройстве")

        progress_dialog.setFixedSize(400, 150)
        progress_layout = QVBoxLayout(progress_dialog)

        if is_visible_area:
            progress_label = QLabel(
                f"Сохранение выбранной области. Уровней масштаба: {len(zoom_levels)}."
            )
        else:
            progress_label = QLabel(
                f"Сохранение карты. Уровней масштаба: {len(zoom_levels)}."
            )
        progress_layout.addWidget(progress_label)

        progress_bar = QProgressBar()
        progress_bar.setRange(0, 100)
        progress_layout.addWidget(progress_bar)

        progress_text = QLabel("Подготовка к загрузке…")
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
            QMessageBox.information(self, "Скачанные карты", "Сохранённых областей пока нет. Найдите нужный участок и нажмите «Скачать офлайн-карту».")
            return
        name, ok = QInputDialog.getItem(self, "Карты на устройстве", f"Сохранено областей: {len(stats['tilesets'])}, {stats['total_size_mb']} МБ. Выберите область для просмотра:", sorted(stats["tilesets"]), 0, False)
        if ok and name:
            b = stats["tilesets"][name]["bounds"]
            bounds = json.dumps([[b[0], b[1]], [b[2], b[3]]])
            self.map_view.page().runJavaScript("map.fitBounds(" + bounds + ");")

    def remove_offline_area(self):
        if not self.tile_manager.offline_tilesets:
            QMessageBox.information(self, "Удаление области", "Сохранённых областей пока нет.")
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
        self.statusBar().showMessage("Включён просмотр карты без сети.")

    def force_online_mode(self):
        self.current_mode = "online"
        self.map_view.page().runJavaScript("switchToOnlineLayer();")
        self.statusBar().showMessage(f"Онлайн-карта: {self.online_basemap['name']}.")

    def clear_browsing_cache(self):
        self.map_view.page().runJavaScript("""
            IntaractOffline.browsingTileCache.clear().then(function() {
                getBridge().browsingCacheCleared(true);
            }).catch(function() { getBridge().browsingCacheCleared(false); });
        """)
