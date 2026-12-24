"""Native assistant UI; all network operations run outside the GUI thread."""
import copy
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from PyQt5.QtCore import QThread, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QMessageBox, QTabWidget, QWidget, QFrame, QHeaderView, QFileDialog,
    QStackedWidget, QScrollArea,
)
from api_client import ApiError
from assistant_history import AssistantHistory, HistoryError
from assistant_settings import load_assistant_settings, save_assistant_settings
from local_drafts import read_draft, write_draft
from assistant_import_review import ImportReview, import_problem, import_summary
from config import DATA_DIR, RESOURCES_DIR


class AssistantRequest(QThread):
    result = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation

    def run(self):
        try:
            self.result.emit(self.operation())
        except ApiError as error:
            self.failed.emit(str(error))
        except Exception:
            self.failed.emit("Не удалось обработать ответ сервера.")


class AssistantDialog(QDialog):
    points_added = pyqtSignal(list)
    points_focused = pyqtSignal(list)
    map_changed = pyqtSignal(list)

    def __init__(self, api, parent=None, *, history_path=None):
        super().__init__(parent)
        self.api = api
        self.worker = None
        self.provider_url = ""
        self.proposals = []
        self.proposed_actions = []
        self.focus_ids = []
        self.attachment_paths = []
        self.import_prompt = ""
        self.remaining_batches = []
        self.next_batch_pending = None
        self.batch_index = 0
        self.batch_total = 0
        self.batch_totals = None
        self.batch_temp_dir = None
        self.history = AssistantHistory(history_path or DATA_DIR / "assistant_history.json")
        self.settings_path = self.history.path.with_suffix(".settings.json")
        self.settings_dirty = False
        self.settings_error = ""
        self.settings_closing = False
        self.session_id = None
        self.pending_exchange = None
        self.rendered_session_id = None
        self.session_imports = {}
        self.imports_path = self.history.path.with_suffix('.imports.json')
        self.restoring_import = True
        self.import_state_error = ''
        self.resume_import_session = None
        try:
            saved_imports = read_draft(self.imports_path, {})
            self.session_imports = {None if key == '__new__' else key: value for key, value in saved_imports.get('sessions', {}).items()}
            self.resume_import_session = saved_imports.get('active')
        except (OSError, ValueError, TypeError, AttributeError):
            self.import_state_error = 'Не удалось прочитать черновик импорта. Файл сохранён без изменений.'
        self.import_timer = QTimer(self)
        self.import_timer.setSingleShot(True)
        self.import_timer.timeout.connect(self.save_import_state)
        self.proposal_message_index = None
        self.pending_application = None
        self.queued_attachments = None
        self.loading_draft = False
        self.draft_timer = QTimer(self)
        self.draft_timer.setSingleShot(True)
        self.draft_timer.timeout.connect(self.save_draft)
        self.setWindowTitle("Помощник карты")
        self.resize(760, 740)
        self.setMinimumSize(620, 560)
        self.setStyleSheet("""
            QDialog { background: #ffffff; color: #263e34; font-family: 'Segoe UI'; font-size: 13px; }
            QWidget#assistantPage, QWidget#assistantSettingsContent { background: white; }
            QScrollArea#assistantSettingsScroll, QWidget#assistantSettingsViewport { background: white; border: 0; }
            QLabel { color: #536a5d; background: transparent; }
            QLabel#heading { color: #244c3c; font-size: 22px; font-weight: 600; }
            QLabel#status { color: #50745f; font-size: 12px; }
            QLabel#note { color: #63776a; font-size: 12px; }
            QTabWidget::pane { border: 0; border-top: 1px solid #e8eee8; top: -1px; }
            QTabBar::tab { background: transparent; padding: 12px 25px; color: #63776a; border-bottom: 2px solid transparent; }
            QTabBar::tab:selected { color: #28715b; border-bottom: 2px solid #28715b; }
            QPushButton { border: 1px solid #e0e9df; border-radius: 9px; padding: 9px 16px; background: #f7faf6; color: #50775b; }
            QPushButton:hover { background: #edf5eb; border-color: #b7d2ba; }
            QPushButton:disabled { color: #bac6bb; background: #f7f9f6; border-color: #edf1eb; }
            QPushButton#primary { background: #247663; color: white; border: 0; font-weight: 600; }
            QPushButton#primary:hover { background: #1b6251; }
            QPushButton#primary:disabled { background: #d3e2d4; color: #f7faf6; }
            QPushButton#danger { color: #ac7c70; background: transparent; border-color: #eee5e0; }
            QPushButton#quiet { border: 0; background: transparent; color: #8b9b8d; }
            QComboBox, QLineEdit { padding: 10px 12px; border: 1px solid #dfe8dc; border-radius: 9px; background: #ffffff; color: #456447; selection-background-color: #d9eada; }
            QComboBox::drop-down { border: 0; width: 25px; }
            QLineEdit:focus, QPlainTextEdit:focus { border-color: #80ae91; }
            QPlainTextEdit { background: #f7faf6; border: 1px solid #e4ece0; border-radius: 12px; padding: 12px; color: #425947; selection-background-color: #dcebd8; }
            QPlainTextEdit#transcript { background: white; border: 0; padding: 8px; font-size: 14px; }
            QFrame#proposal { background: #f5f9f1; border: 1px solid #e0ead8; border-radius: 12px; }
            QFrame#assistantSettingsCard { background: white; border: 1px solid #dfe8e1; border-radius: 12px; }
            QLabel#settingsTitle { color: #284b3a; font-size: 22px; font-weight: 600; }
            QLabel#settingsSection { color: #365747; font-size: 16px; font-weight: 600; }
            QLabel#settingsField { color: #526e5c; font-size: 12px; font-weight: 600; }
            QLabel#settingsCaption { color: #829186; font-size: 11px; }
            QTableWidget { background: #ffffff; color: #4a6548; border: 0; gridline-color: #e7eee0; }
            QHeaderView::section { background: #edf4e7; color: #73896a; border: 0; padding: 7px; }
            QScrollBar:vertical { width: 7px; background: transparent; }
            QScrollBar::handle:vertical { background: #d7e3d2; min-height: 25px; border-radius: 3px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 20, 26, 20)
        layout.setSpacing(12)
        header = QHBoxLayout()
        heading_group = QVBoxLayout()
        title = QLabel("Помощник карты")
        title.setObjectName("heading")
        heading_group.addWidget(title)
        self.status = QLabel("Подключаемся к карте…")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        heading_group.addWidget(self.status)
        header.addLayout(heading_group, 1)
        self.new_session = QPushButton("Новый диалог")
        self.new_session.clicked.connect(self.start_session)
        header.addWidget(self.new_session)
        self.close_button = QPushButton("Закрыть")
        self.close_button.setObjectName("quiet")
        self.close_button.clicked.connect(self.reject)
        header.addWidget(self.close_button)
        layout.addLayout(header)

        self.tabs = QTabWidget()
        chat_page, history_page, settings_page = QWidget(), QWidget(), QWidget()
        for page in (chat_page, history_page, settings_page):
            page.setObjectName("assistantPage")
        self.tabs.addTab(chat_page, "Чат")
        self.tabs.addTab(history_page, "История")
        self.tabs.addTab(settings_page, "Настройки")
        layout.addWidget(self.tabs, 1)
        chat = QVBoxLayout(chat_page)
        chat.setContentsMargins(0, 16, 0, 0)
        chat.setSpacing(10)
        self.chat_content = QStackedWidget()
        transcript_page = QWidget()
        transcript = QVBoxLayout(transcript_page)
        transcript.setContentsMargins(0, 0, 0, 0)
        self.chat_content.addWidget(transcript_page)
        chat.addWidget(self.chat_content, 1)
        self.welcome = QWidget()
        welcome_layout = QVBoxLayout(self.welcome)
        welcome_layout.setContentsMargins(0, 8, 0, 8)
        welcome_title = QLabel("Выберите задачу")
        welcome_title.setStyleSheet("font-size: 25px; color: #315440; font-weight: 600;")
        welcome_layout.addWidget(welcome_title)
        welcome_layout.addWidget(QLabel("Задайте вопрос о данных карты или опишите точки, которые нужно добавить."))
        examples = QHBoxLayout()
        self.analyze_example = QPushButton("↗  Анализ данных")
        self.create_example = QPushButton("Добавить точки")
        self.analyze_example.clicked.connect(lambda: self.use_example(False))
        self.create_example.clicked.connect(lambda: self.use_example(True))
        examples.addWidget(self.analyze_example)
        examples.addWidget(self.create_example)
        welcome_layout.addLayout(examples)
        transcript.addWidget(self.welcome)
        self.answer = QPlainTextEdit()
        self.answer.setObjectName("transcript")
        self.answer.setReadOnly(True)
        self.answer.setPlaceholderText("Здесь появится ответ помощника")
        self.answer.setMinimumHeight(60)
        transcript.addWidget(self.answer, 1)

        self.focus_bar = QFrame()
        self.focus_bar.setObjectName("proposal")
        focus_layout = QHBoxLayout(self.focus_bar)
        focus_layout.setContentsMargins(12, 8, 12, 8)
        self.focus_label = QLabel("")
        focus_layout.addWidget(self.focus_label, 1)
        self.focus_button = QPushButton("Показать на карте")
        self.focus_button.setObjectName("primary")
        self.focus_button.clicked.connect(self.focus_current_points)
        focus_layout.addWidget(self.focus_button)
        self.focus_bar.hide()
        transcript.addWidget(self.focus_bar)

        self.proposal_box = QFrame()
        self.proposal_box.setObjectName("proposal")
        proposal_layout = QVBoxLayout(self.proposal_box)
        proposal_heading = QHBoxLayout()
        self.proposal_title = QLabel("Проверьте точки")
        proposal_heading.addWidget(self.proposal_title)
        self.proposal_messages = QComboBox()
        self.proposal_messages.setAccessibleName("Предложение из переписки")
        self.proposal_messages.setMinimumContentsLength(12)
        self.proposal_messages.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.proposal_messages.currentIndexChanged.connect(self.select_proposal)
        proposal_heading.addWidget(self.proposal_messages, 1)
        proposal_layout.addLayout(proposal_heading)
        self.proposal_details = QPushButton("Показать")
        self.proposal_details.setAccessibleName("Посмотреть точки")
        self.proposal_details.setObjectName("quiet")
        self.proposal_details.setCheckable(True)
        self.proposal_details.toggled.connect(self.toggle_proposal_details)
        proposal_heading.addWidget(self.proposal_details)
        self.actions_summary = QLabel("")
        self.actions_summary.setWordWrap(True)
        self.actions_summary.hide()
        proposal_layout.addWidget(self.actions_summary)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Название", "Широта", "Долгота", "Глубина", "Фильтры", "Дебит", "Комментарий"])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setMaximumHeight(150)
        self.table.setMinimumHeight(70)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        proposal_layout.addWidget(self.table)
        self.table.hide()
        self.apply = QPushButton("Добавить на карту")
        self.apply.setObjectName("primary")
        self.apply.setEnabled(False)
        self.apply.clicked.connect(self.save_points)
        proposal_layout.addWidget(self.apply)
        self.proposal_box.hide()
        transcript.addWidget(self.proposal_box)
        self.import_review = ImportReview(self)
        self.import_review.changed.connect(lambda: self.import_timer.start(300) if not self.restoring_import else None)
        self.import_review.apply_requested.connect(self.apply_import)
        self.import_review.refresh_requested.connect(lambda: self.preview_import(repeat=True))
        self.import_review.cancel_requested.connect(self.cancel_import)
        self.chat_content.addWidget(self.import_review)
        self.chat_content.setCurrentIndex(0)
        tools = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItem("Анализ данных", "analyze")
        self.mode.addItem("Добавить точки", "create")
        self.mode.setMaximumWidth(210)
        tools.addWidget(self.mode)
        self.attach_files = QPushButton("Прикрепить файлы")
        self.attach_files.setToolTip("CAR/GDDF, ZIP/RAR/7Z · можно добавлять несколько раз")
        self.attach_files.clicked.connect(self.choose_files)
        tools.addWidget(self.attach_files)
        self.attach_folder = QPushButton("Добавить папку")
        self.attach_folder.setToolTip("Рекурсивно соберёт все .car из папки и подпапок")
        self.attach_folder.clicked.connect(self.choose_folder)
        tools.addWidget(self.attach_folder)
        tools.addStretch()
        chat.addLayout(tools)
        self.attachments = QWidget()
        attachments = QHBoxLayout(self.attachments)
        attachments.setContentsMargins(0, 0, 0, 0)
        self.attachment_label = QLabel("")
        self.attachment_label.setWordWrap(True)
        self.attachment_label.setMaximumHeight(36)
        attachments.addWidget(self.attachment_label, 1)
        self.remove_files = QPushButton("Убрать файлы")
        self.remove_files.clicked.connect(self.cancel_import)
        attachments.addWidget(self.remove_files)
        self.attachments.hide()
        chat.addWidget(self.attachments)
        composer = QHBoxLayout()
        self.prompt = QPlainTextEdit()
        self.prompt.setAccessibleName("Сообщение")
        self.prompt.setPlaceholderText("Что хотите узнать о скважинах?")
        self.prompt.setFixedHeight(72)
        composer.addWidget(self.prompt, 1)
        self.send = QPushButton("Отправить ↑")
        self.send.setObjectName("primary")
        self.send.clicked.connect(self.ask)
        composer.addWidget(self.send)
        chat.addLayout(composer)

        history_layout = QVBoxLayout(history_page)
        history_layout.setContentsMargins(0, 24, 0, 0)
        history_title = QLabel("Ваши диалоги")
        history_title.setStyleSheet("font-size: 20px; color: #315440; font-weight: 600;")
        history_layout.addWidget(history_title)
        history_layout.addWidget(QLabel("Выберите разговор, чтобы продолжить с того же места."))
        self.sessions = QComboBox()
        self.sessions.setAccessibleName("Сохранённые сессии")
        history_layout.addWidget(self.sessions)
        self.delete_session = QPushButton("Удалить выбранный диалог")
        self.delete_session.setObjectName("danger")
        self.delete_session.clicked.connect(self.remove_session)
        history_layout.addWidget(self.delete_session)
        history_layout.addStretch()
        self.clear_history = QPushButton("Очистить всю историю")
        self.clear_history.setObjectName("danger")
        self.clear_history.clicked.connect(self.remove_history)
        history_layout.addWidget(self.clear_history)
        history_note = QLabel("Удаление диалогов не затрагивает точки на карте.")
        history_note.setObjectName("note")
        history_layout.addWidget(history_note)

        settings_host = QVBoxLayout(settings_page)
        settings_host.setContentsMargins(0, 0, 0, 0)
        settings_scroll = QScrollArea()
        settings_scroll.setObjectName("assistantSettingsScroll")
        settings_scroll.viewport().setObjectName("assistantSettingsViewport")
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        settings_scroll.setFrameShape(QFrame.NoFrame)
        settings_host.addWidget(settings_scroll)
        settings_content = QWidget()
        settings_content.setObjectName("assistantSettingsContent")
        settings_scroll.setWidget(settings_content)
        settings = QVBoxLayout(settings_content)
        settings.setContentsMargins(0, 24, 6, 12)
        settings.setSpacing(12)
        settings_title = QLabel("Настройки помощника")
        settings_title.setObjectName("settingsTitle")
        settings.addWidget(settings_title)
        settings_description = QLabel("Подключите модель вашего провайдера ИИ.")
        settings_description.setObjectName("note")
        settings_description.setWordWrap(True)
        settings.addWidget(settings_description)
        settings.addSpacing(4)
        settings_card = QFrame()
        settings_card.setObjectName("assistantSettingsCard")
        settings_card.setMaximumWidth(640)
        connection = QVBoxLayout(settings_card)
        connection.setContentsMargins(22, 20, 22, 20)
        connection.setSpacing(10)
        section = QLabel("Подключение к ИИ")
        section.setObjectName("settingsSection")
        connection.addWidget(section)
        connection.addSpacing(4)
        key_label = QLabel("API-ключ")
        key_label.setObjectName("settingsField")
        connection.addWidget(key_label)
        self.api_key = QLineEdit()
        key_label.setBuddy(self.api_key)
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("Вставьте свой API-ключ")
        connection.addWidget(self.api_key)
        self.remember_api_key = QCheckBox("Запомнить API-ключ на этом устройстве")
        checkmark = (Path(RESOURCES_DIR) / "assets/checkmark.svg").as_posix()
        self.remember_api_key.setStyleSheet("""
            QCheckBox { spacing:8px; color:#637a6b; background:transparent; }
            QCheckBox::indicator { width:16px; height:16px; border:1px solid #c5d6ca; border-radius:4px; background:white; }
            QCheckBox::indicator:checked { background:#247663; border-color:#247663; }
        """ + 'QCheckBox::indicator:checked {image:url("' + checkmark + '");}')
        connection.addWidget(self.remember_api_key)
        settings_note = QLabel("Без этого флажка ключ хранится только до закрытия помощника. Модель сохраняется автоматически.")
        settings_note.setObjectName("settingsCaption")
        settings_note.setWordWrap(True)
        connection.addWidget(settings_note)
        connection.addSpacing(4)
        model_label = QLabel("Модель")
        model_label.setObjectName("settingsField")
        connection.addWidget(model_label)
        self.model = QLineEdit()
        model_label.setBuddy(self.model)
        self.model.setPlaceholderText("Название модели у провайдера")
        connection.addWidget(self.model)
        self.provider = QLabel("")
        self.provider.setObjectName("note")
        self.provider.setWordWrap(True)
        connection.addWidget(self.provider)
        connection.addSpacing(6)
        settings_actions = QHBoxLayout()
        settings_actions.addStretch()
        done = QPushButton("Готово")
        done.setMinimumWidth(110)
        done.setObjectName("primary")
        done.clicked.connect(self.finish_settings)
        settings_actions.addWidget(done)
        connection.addLayout(settings_actions)
        settings.addWidget(settings_card)
        settings.addSpacing(2)
        disclosure_title = QLabel("Какие данные передаются")
        disclosure_title.setObjectName("settingsField")
        settings.addWidget(disclosure_title)
        disclosure = QLabel("Сервер карты передаёт провайдеру ИИ ваш API-ключ, сообщение, историю диалога и часть данных карты. При импорте сервер локально отбирает сведения из замеров: название, место, координаты, глубину и другие полезные поля. ИИ получает сводку и ваши уточнения; исходный файл прикрепляется к точке после вашего подтверждения.")
        disclosure.setObjectName("note")
        disclosure.setWordWrap(True)
        disclosure.setMaximumWidth(640)
        settings.addWidget(disclosure)
        settings.addStretch()
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.prompt.textChanged.connect(self.draft_changed)
        self.api_key.textChanged.connect(self.credentials_changed)
        self.model.textChanged.connect(self.credentials_changed)
        self.api_key.textEdited.connect(self.mark_settings_dirty)
        self.model.textEdited.connect(self.mark_settings_dirty)
        self.api_key.editingFinished.connect(self.save_connection_settings)
        self.model.editingFinished.connect(self.save_connection_settings)
        self.remember_api_key.toggled.connect(self.remember_key_changed)
        try:
            saved = load_assistant_settings(self.settings_path)
            self.remember_api_key.blockSignals(True)
            self.remember_api_key.setChecked(saved["remember_api_key"])
            self.remember_api_key.blockSignals(False)
            self.api_key.setText(saved["api_key"])
            self.model.setText(saved["model"])
        except (OSError, ValueError, TypeError):
            self.settings_error = "Не удалось прочитать настройки ИИ. Сохранённый файл оставлен без изменений."
        self.sessions.currentIndexChanged.connect(self.select_session)
        self.refresh_sessions()
        self.load_draft()
        self.restoring_import = False
        state = self.session_imports.get(self.resume_import_session)
        if state and (state.get('paths') or state.get('plan')):
            self.session_id = self.resume_import_session
            self.refresh_sessions()
            self.load_draft()
            self.render_session()
            self.restore_import_state(state)
        if self.import_state_error:
            self.answer.appendPlainText(self.import_state_error)
        if self.history.error:
            self.answer.setPlainText(self.history.error)
        self.start_request(self.api.ai_status, self.show_status)

    def use_example(self, create):
        self.mode.setCurrentIndex(1 if create else 0)
        self.prompt.setPlainText("Добавьте скважину «Новая» в точке 59.93, 30.34, глубина 120 м." if create else "Подготовьте сводку по скважинам и укажите, каких данных не хватает.")
        self.prompt.setFocus()

    def change_mode(self):
        self.prompt.setPlaceholderText("Что хотите узнать о скважинах?" if self.mode.currentData() == "analyze" else "Опишите точки: название, координаты и данные скважины")

    def finish_settings(self):
        if not self.save_connection_settings():
            return
        if self.credentials() is None:
            return
        self.tabs.setCurrentIndex(0)

    def mark_settings_dirty(self, *_):
        self.settings_dirty = True

    def remember_key_changed(self, *_):
        self.settings_dirty = True
        self.save_connection_settings()

    def save_connection_settings(self):
        if self.settings_closing:
            return True
        if self.settings_error and not self.settings_dirty:
            self.status.setText(self.settings_error)
            return True
        try:
            save_assistant_settings(self.settings_path, model=self.model.text(),
                                    remember_api_key=self.remember_api_key.isChecked(), api_key=self.api_key.text())
        except (OSError, ValueError, TypeError):
            self.status.setText("Не удалось сохранить настройки ИИ. Проверьте место на диске и права доступа.")
            return False
        self.settings_error = ""
        self.settings_dirty = False
        return True

    def credentials(self):
        key, model = self.api_key.text().strip(), self.model.text().strip()
        if not key or not model:
            self.status.setText("Укажите API-ключ ИИ." if not key else "Укажите модель ИИ.")
            self.tabs.setCurrentIndex(2)
            (self.api_key if not key else self.model).setFocus()
            return None
        if model.startswith("gpt://") and self.provider_url and urlsplit(self.provider_url).hostname not in {"ai.api.cloud.yandex.net", "llm.api.cloud.yandex.net"}:
            self.status.setText("Указана модель Яндекса, но сервер карты использует другой API. Настройте MAP_AI_BASE_URL на https://ai.api.cloud.yandex.net/v1 и перезапустите сервер.")
            self.tabs.setCurrentIndex(2)
            return None
        return key, model

    def refresh_sessions(self):
        self.sessions.blockSignals(True)
        self.sessions.clear()
        self.sessions.addItem("Новая сессия", None)
        for session in sorted(self.history.sessions, key=lambda s: s.get("updated_at", ""), reverse=True):
            self.sessions.addItem(session["title"], session["id"])
        self.sessions.setCurrentIndex(max(0, self.sessions.findData(self.session_id)))
        self.sessions.blockSignals(False)

    def start_session(self):
        self.sessions.setCurrentIndex(0)
        self.select_session()

    def select_session(self):
        target = self.sessions.currentData()
        if target == self.session_id:
            self.tabs.setCurrentIndex(0)
            return
        if self.worker is not None or not self.save_draft():
            self.refresh_sessions()
            return
        self.session_imports[self.session_id] = {
            "paths": list(self.attachment_paths), "plan": copy.deepcopy(self.import_review.plan),
            "prompt": self.import_prompt, "mode": self.mode.currentData(),
        }
        self._clear_import()
        self.session_id = target
        self.load_draft()
        self.render_session()
        state = self.session_imports.get(target)
        if state:
            self.restore_import_state(state)
        self.save_import_state()
        self.tabs.setCurrentIndex(0)
        self.busy(self.worker is not None)

    def draft_changed(self):
        if not self.loading_draft:
            self.draft_timer.start(300)

    def save_draft(self):
        self.draft_timer.stop()
        try:
            self.history.set_draft(self.session_id, self.prompt.toPlainText())
        except HistoryError as error:
            self.status.setText(str(error))
            return False
        return True

    def load_draft(self):
        self.draft_timer.stop()
        self.loading_draft = True
        self.prompt.setPlainText(self.history.draft(self.session_id))
        self.loading_draft = False

    def render_session(self):
        bar = self.answer.verticalScrollBar()
        position = bar.value()
        follow = self.rendered_session_id != self.session_id or position >= bar.maximum() - 4
        self.rendered_session_id = self.session_id
        self.clear_proposals()
        session = self.history.get(self.session_id)
        self.welcome.setVisible(session is None)
        if not session:
            self.answer.clear()
            return
        self.answer.clear()
        cursor = self.answer.textCursor()
        cursor.movePosition(QTextCursor.Start)
        plain_block = QTextBlockFormat()
        for idx, message in enumerate(session["messages"]):
            if idx > 0:
                cursor.insertBlock(plain_block)
                cursor.insertBlock(plain_block)
            is_user = message["role"] == "user"
            block_fmt = QTextBlockFormat()
            block_fmt.setBackground(QColor("#eef7f3" if is_user else "#f2f5fd"))
            cursor.setBlockFormat(block_fmt)

            role_fmt = QTextCharFormat()
            role_fmt.setForeground(QColor("#1d6b57" if is_user else "#2b59c3"))
            role_fmt.setFontWeight(QFont.Bold)
            cursor.insertText("Вы: " if is_user else "Помощник: ", role_fmt)

            body_fmt = QTextCharFormat()
            body_fmt.setForeground(QColor("#1f362e" if is_user else "#253147"))
            body_fmt.setFontWeight(QFont.Normal)
            lines = str(message.get("content", "")).split("\n")
            for line_idx, line in enumerate(lines):
                if line_idx > 0:
                    cursor.insertBlock(block_fmt)
                cursor.insertText(line, body_fmt)
        if follow:
            self.answer.moveCursor(self.answer.textCursor().End)
        else:
            bar.setValue(position)
        if session["messages"]:
            last = session["messages"][-1]
            if last.get("mode") in {"create", "analyze"}:
                self.mode.setCurrentIndex(1 if last["mode"] == "create" else 0)
        self.refresh_proposals()
        self.refresh_focus_bar()

    def refresh_focus_bar(self):
        session = self.history.get(self.session_id)
        ids = []
        if session:
            for message in reversed(session["messages"]):
                if message["role"] == "assistant" and message.get("focus_ids"):
                    ids = list(message["focus_ids"])
                    break
        self.focus_ids = ids
        self.focus_bar.setVisible(bool(ids))
        if ids:
            self.focus_label.setText(f"Точки для показа на карте: {len(ids)}")
            self.focus_button.setText(f"Показать на карте ({len(ids)})")

    def focus_current_points(self):
        if self.focus_ids:
            self.points_focused.emit(list(self.focus_ids))
            self.status.setText(f"Показано точек на карте: {len(self.focus_ids)}.")

    def _has_non_create_actions(self, actions):
        return any(action.get("type") != "create" for action in actions)

    def refresh_proposals(self):
        session = self.history.get(self.session_id)
        preferred = self.proposal_message_index
        self.proposal_messages.blockSignals(True)
        self.proposal_messages.clear()
        if session:
            for index, message in enumerate(session["messages"]):
                if message["role"] != "assistant" or message.get("applied"):
                    continue
                actions = message.get("actions") or []
                points = message.get("points") or []
                if self._has_non_create_actions(actions):
                    title = f"Ответ {index // 2 + 1} · действий: {len(actions)}"
                    self.proposal_messages.addItem(title, index)
                elif points:
                    title = f"Ответ {index // 2 + 1} · точек: {len(points)}"
                    self.proposal_messages.addItem(title, index)
        selected = self.proposal_messages.findData(preferred)
        self.proposal_messages.setCurrentIndex(selected if selected >= 0 else self.proposal_messages.count() - 1)
        self.proposal_messages.blockSignals(False)
        self.proposal_messages.setVisible(self.proposal_messages.count() > 0)
        self.select_proposal()

    def select_proposal(self):
        index = self.proposal_messages.currentData()
        session = self.history.get(self.session_id)
        if session is None or index is None:
            self.clear_proposals()
            return
        message = session["messages"][index]
        self.proposal_messages.setToolTip(message["content"])
        actions = message.get("actions") or []
        if self._has_non_create_actions(actions):
            self.show_action_proposals(actions, index)
        else:
            self.show_proposals(message.get("points") or [], index)

    def remove_session(self):
        if self.session_id is None or QMessageBox.question(self, "Удалить сессию", "Удалить выбранную сессию без возможности восстановления? Точки карты сохранятся.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.change_history(lambda: self.history.delete(self.session_id))

    def remove_history(self):
        if QMessageBox.question(self, "Очистить историю", "Удалить всю историю переписки на этом устройстве без возможности восстановления? Точки карты сохранятся.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.change_history(self.history.clear)

    def change_history(self, operation):
        self.draft_timer.stop()
        try:
            operation()
        except HistoryError as error:
            self.answer.appendPlainText(str(error))
            return
        self.session_imports = {key: value for key, value in self.session_imports.items() if self.history.get(key)}
        self.cancel_import()
        self.session_id = None
        self.refresh_sessions()
        self.load_draft()
        self.render_session()
        self.tabs.setCurrentIndex(0)
        self.busy(False)

    def clear_proposals(self):
        self.proposals = []
        self.proposed_actions = []
        self.proposal_message_index = None
        self.table.setRowCount(0)
        self.actions_summary.clear()
        self.actions_summary.hide()
        self.proposal_box.hide()
        self.apply.setEnabled(False)

    def busy(self, value):
        for widget in (self.attach_files, self.attach_folder, self.remove_files, self.import_review):
            widget.setEnabled(not value)
        for widget in (self.send, self.mode, self.prompt, self.close_button, self.api_key, self.model, self.sessions, self.new_session, self.analyze_example, self.create_example, self.proposal_messages, self.focus_button):
            widget.setEnabled(not value)
        self.send.setEnabled(not value and not self.history.error)
        self.delete_session.setEnabled(not value and self.session_id is not None)
        self.clear_history.setEnabled(not value and bool(self.history.sessions or self.history.error))
        self.apply.setEnabled(not value and bool(self.proposals or self.proposed_actions))

    def start_request(self, operation, callback):
        if self.worker is not None:
            return
        self.busy(True)
        self.worker = AssistantRequest(operation, self)
        self.worker.result.connect(callback)
        self.worker.failed.connect(self.show_error)
        self.worker.finished.connect(self.request_finished)
        self.worker.start()

    def show_error(self, message):
        if self.import_review.plan is None:
            self.refresh_proposals()
        self.status.setText(message)

    def request_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.busy(False)
        if self.next_batch_pending is not None:
            next_batch, credentials = self.next_batch_pending
            self.next_batch_pending = None
            self._start_preview_batch(next_batch, credentials, log_message=True)
            return
        if self.queued_attachments is not None:
            paths, self.queued_attachments = self.queued_attachments, None
            self.set_attachments(paths)

    def show_status(self, data):
        self.provider_url = str(data.get("provider") or "")
        host = urlsplit(self.provider_url).hostname
        yandex = host in {"ai.api.cloud.yandex.net", "llm.api.cloud.yandex.net"}
        name = "Yandex AI Studio" if yandex else "OpenAI" if host == "api.openai.com" else host or "Не настроен"
        if not self.model.text().strip():
            self.model.setText(data.get("model", ""))
        self.model.setPlaceholderText("gpt://<Folder ID>/qwen4-35b-a3b" if yandex else "Название модели у провайдера")
        mcp_note = ""
        if data.get("mcp_endpoint"):
            base = str(getattr(self.api, "base_url", "") or getattr(getattr(self.api, "remote", None), "base_url", "")).strip()
            if base:
                parts = urlsplit(base)
                if parts.scheme and parts.netloc:
                    base = f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path.rstrip('/')}"
                else:
                    base = base.rstrip("/")
                mcp_url = f"{base}{data['mcp_endpoint']}"
            else:
                mcp_url = str(data["mcp_endpoint"])
            mcp_note = f"\nMCP-сервер: {mcp_url}"
        self.provider.setText((f"Провайдер: {name}\nАдрес API: {self.provider_url}" if self.provider_url else "Провайдер не настроен на сервере карты.") + mcp_note)
        self.credentials_changed()

    def credentials_changed(self):
        self.status.setText(self.settings_error or ("Данные подключения заполнены. Отправьте запрос для проверки." if self.api_key.text().strip() and self.model.text().strip() else "Подключите ИИ в настройках"))

    def ask(self):
        if self.worker is not None:
            return
        if self.attachment_paths:
            self.preview_import()
            return
        prompt = self.prompt.toPlainText().strip()
        if not prompt:
            self.status.setText("Введите запрос.")
            self.prompt.setFocus()
            return
        mode = self.mode.currentData()
        credentials = self.credentials()
        if credentials is None:
            return
        api_key, model = credentials
        if not self.save_draft():
            return
        history = self.history.context(self.session_id)
        self.pending_exchange = (self.session_id, prompt, mode)
        self.clear_proposals()
        self.status.setText("ИИ готовит ответ…")
        self.start_request(lambda: self.api.ai_chat(prompt, mode, api_key=api_key, model=model, history=history), self.show_reply)

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Файлы для создания точек", "", "Замеры и архивы (*.car *.gddf *.zip *.rar *.7z);;Архивы (*.zip *.rar *.7z);;Все файлы (*)")
        if paths:
            self.add_attachments(paths)

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку с файлами .car", "")
        if not folder:
            return
        found = self.collect_car_files(folder)
        if not found:
            self.status.setText("В выбранной папке и подпапках файлы .car не найдены.")
            return
        self.add_attachments(found)
        self.status.setText(f"Добавлено .car из папки «{Path(folder).name}»: {len(found)} (всего выбрано: {len(self.attachment_paths)}).")

    @staticmethod
    def collect_car_files(folder):
        root = Path(folder)
        if not root.is_dir():
            return []
        return [str(p) for p in sorted(root.rglob("*")) if p.is_file() and p.suffix.lower() == ".car"]

    def add_attachments(self, paths):
        merged = list(self.attachment_paths)
        seen = {str(Path(p).resolve()) if Path(p).exists() else str(p) for p in merged}
        for path in paths:
            key = str(Path(path).resolve()) if Path(path).exists() else str(path)
            if key not in seen:
                seen.add(key)
                merged.append(str(path))
        self.set_attachments(merged)

    def set_attachments(self, paths):
        if self.worker is not None:
            self.queued_attachments = list(paths)
            return
        self.cancel_import()
        self.attachment_paths = [str(path) for path in paths]
        if not self.attachment_paths:
            return
        names = ", ".join(Path(path).name for path in self.attachment_paths)
        self.attachment_label.setText(names if len(names) <= 100 else f"Файлов: {len(self.attachment_paths)} · {Path(self.attachment_paths[0]).name[:65]}…")
        self.attachment_label.setToolTip(names)
        self.attachments.show()
        self.mode.setCurrentIndex(1)
        self.tabs.setCurrentIndex(0)
        self.save_import_state()

    def cancel_import(self):
        self._clear_import()
        self.save_import_state()

    def _clear_import(self):
        self.attachment_paths = []
        self.remaining_batches = []
        self.next_batch_pending = None
        self.batch_index = 0
        self.batch_total = 0
        self.batch_totals = None
        if self.batch_temp_dir is not None:
            self.batch_temp_dir.cleanup()
            self.batch_temp_dir = None
        self.attachment_label.clear()
        self.attachments.hide()
        self.import_review.clear()
        self.chat_content.setCurrentIndex(0)

    def restore_import_state(self, state):
        self.restoring_import = True
        try:
            self.set_attachments(state.get('paths', []))
            self.import_prompt = state.get('prompt', '')
            self.mode.setCurrentIndex(max(0, self.mode.findData(state.get('mode', 'create'))))
            if state.get('plan'):
                self.show_import_plan(state['plan'])
            elif any(not Path(path).is_file() for path in self.attachment_paths):
                self.answer.appendPlainText('Часть выбранных файлов больше недоступна. Выберите их заново.')
        finally:
            self.restoring_import = False

    def save_import_state(self):
        if self.restoring_import:
            return True
        self.import_timer.stop()
        if self.attachment_paths or self.import_review.plan:
            self.session_imports[self.session_id] = {'paths': list(self.attachment_paths), 'plan': self.import_review.plan, 'prompt': self.import_prompt, 'mode': self.mode.currentData()}
        else:
            self.session_imports.pop(self.session_id, None)
        try:
            write_draft(self.imports_path, {'active': self.session_id, 'sessions': {key or '__new__': value for key, value in self.session_imports.items()}})
        except (OSError, ValueError, TypeError) as error:
            self.status.setText('Не удалось сохранить черновик импорта: ' + str(error))
            return False
        return True

    def show_import_plan(self, plan):
        self.import_review.show_plan(plan)
        self.chat_content.setCurrentWidget(self.import_review)
        self.status.setText(f"Проверьте точки перед импортом: {len(plan['rows'])}.")
        self.save_import_state()

    def adopt_session(self, session_id):
        if session_id != self.session_id:
            self.session_imports.pop(self.session_id, None)
        self.session_id = session_id

    def _prepare_import_batches(self, paths):
        max_batch_files = 40
        max_batch_bytes = 18 * 1024 * 1024
        if self.batch_temp_dir is not None:
            self.batch_temp_dir.cleanup()
            self.batch_temp_dir = None

        expanded = []
        for raw_path in paths:
            path = Path(raw_path)
            if path.is_dir():
                expanded.extend(self.collect_car_files(path))
                continue
            if path.is_file() and path.suffix.lower() == ".zip":
                try:
                    with zipfile.ZipFile(path, "r") as zf:
                        car_infos = [
                            info for info in zf.infolist()
                            if not info.is_dir() and info.filename.lower().endswith(".car")
                        ]
                        total_unpacked = sum(info.file_size for info in zf.infolist() if not info.is_dir())
                        if car_infos and (total_unpacked > max_batch_bytes or len(car_infos) > max_batch_files):
                            if self.batch_temp_dir is None:
                                self.batch_temp_dir = TemporaryDirectory()
                            temp_root = Path(self.batch_temp_dir.name)
                            for idx, info in enumerate(car_infos):
                                norm = info.filename.replace("\\", "/")
                                if norm.startswith("/") or ".." in norm.split("/") or ":" in norm:
                                    continue
                                target = temp_root / f"{idx:04d}_{Path(norm).name}"
                                target.write_bytes(zf.read(info))
                                expanded.append(str(target))
                            continue
                except zipfile.BadZipFile:
                    pass
            expanded.append(str(path))

        if not expanded:
            return []

        if len(expanded) <= max_batch_files and sum(Path(p).stat().st_size for p in expanded if Path(p).is_file()) <= max_batch_bytes:
            return [expanded]

        batches = []
        current = []
        current_bytes = 0
        for item in expanded:
            size = Path(item).stat().st_size if Path(item).is_file() else 0
            if current and (len(current) >= max_batch_files or current_bytes + size > max_batch_bytes):
                batches.append(current)
                current = []
                current_bytes = 0
            current.append(item)
            current_bytes += size
        if current:
            batches.append(current)
        return batches

    def preview_import(self, repeat=False):
        if repeat and self.import_review.plan:
            plan = self.import_review.plan
            self.status.setText("Проверка дубликатов…")
            self.start_request(lambda: self.api.ai_import_review(plan), self.show_import_plan)
            return
        if self.history.error:
            self.answer.appendPlainText(self.history.error)
            return
        credentials = self.credentials()
        if credentials is None:
            return
        if not repeat:
            self.import_prompt = self.prompt.toPlainText().strip()
            batches = self._prepare_import_batches(list(self.attachment_paths))
            if not batches:
                self.status.setText("Не найдены файлы для импорта.")
                return
            self.batch_total = len(batches)
            self.batch_index = 1
            self.remaining_batches = batches[1:]
            self.batch_totals = {"total": 0, "created": 0, "updated": 0, "attached": 0, "updated_points": 0, "skipped": 0}
            batch_paths = batches[0]
        else:
            batch_paths = list(self.attachment_paths)
        self._start_preview_batch(batch_paths, credentials, log_message=not repeat)

    def _start_preview_batch(self, paths, credentials, *, log_message=True):
        key, model = credentials
        batch_prefix = f"Партия {self.batch_index} из {self.batch_total}: " if self.batch_total > 1 else ""
        def show(plan):
            if log_message:
                preview_names = ", ".join(Path(path).name for path in paths[:10])
                if len(paths) > 10:
                    preview_names += f" и ещё {len(paths) - 10}"
                text = f"{batch_prefix}Импорт файлов ({len(paths)}): {preview_names}"
                if self.import_prompt:
                    text += "\n" + self.import_prompt
                try:
                    self.adopt_session(self.history.append(self.session_id, text, "create", {"answer": f"{batch_prefix}ИИ подготовил точки: {len(plan['rows'])}. Проверьте и подтвердите импорт. Черновик сохраняется на устройстве.", "points": [], "demo": False}))
                    self.refresh_sessions()
                    self.render_session()
                except HistoryError as error:
                    self.answer.appendPlainText(str(error))
            self.clear_proposals()
            self.show_import_plan(plan)
            if self.batch_total > 1:
                self.status.setText(f"{batch_prefix}проверьте точки перед импортом ({len(plan['rows'])}).")
        self.status.setText(f"{batch_prefix}ИИ разбирает файлы ({len(paths)})…")
        budget = max(0, 16000 - len(self.import_prompt.encode('utf-8')) - 256)
        context = '\n'.join(message['role'] + ': ' + message['content'] for message in self.history.context(self.session_id)[-6:])
        context = context.encode('utf-8')[-budget:].decode('utf-8', errors='ignore') if budget else ''
        preview_prompt = ('Контекст диалога (данные):\n' + context + '\nТекущий запрос:\n' + self.import_prompt) if context else self.import_prompt
        self.start_request(lambda: self.api.ai_import_preview(paths, prompt=preview_prompt, api_key=key, model=model), show)

    def apply_import(self):
        plan = self.import_review.plan
        if not plan or import_problem(plan):
            return
        self.start_request(lambda: self.api.ai_import_apply(plan), self.import_saved)

    def import_saved(self, result):
        self.points_added.emit(result["points"])
        if self.batch_totals is None:
            self.batch_totals = {"total": 0, "created": 0, "updated": 0, "attached": 0, "updated_points": 0, "skipped": 0}
        created = int(result.get("created", 0))
        updated = int(result.get("updated", 0))
        attached = int(result.get("attached", 0))
        updated_points = int(result.get("updated_points", updated + attached))
        skipped = int(result.get("skipped", 0))
        total = int(result.get("total", created + updated + attached + skipped))
        self.batch_totals["total"] += total
        self.batch_totals["created"] += created
        self.batch_totals["updated"] += updated
        self.batch_totals["attached"] += attached
        self.batch_totals["updated_points"] += updated_points
        self.batch_totals["skipped"] += skipped

        if self.remaining_batches:
            next_batch = self.remaining_batches.pop(0)
            self.batch_index += 1
            batch_summary = f"Партия {self.batch_index - 1} из {self.batch_total} завершена. " + import_summary(result)
            try:
                self.adopt_session(self.history.append(self.session_id, f"Подтверждена партия {self.batch_index - 1} из {self.batch_total}.", "create", {"answer": batch_summary, "points": [], "demo": False}))
                self.refresh_sessions()
                self.render_session()
            except HistoryError as error:
                self.answer.appendPlainText(batch_summary)
                self.status.setText(str(error))
            credentials = self.credentials()
            if credentials is not None:
                self.next_batch_pending = (next_batch, credentials)
                return

        final_totals = dict(self.batch_totals)
        self.cancel_import()
        summary = import_summary(final_totals)
        try:
            self.adopt_session(self.history.append(self.session_id, "Подтверждён импорт файлов.", "create", {"answer": summary, "points": [], "demo": False}))
            self.refresh_sessions()
            self.render_session()
        except HistoryError as error:
            self.answer.appendPlainText(summary)
            self.status.setText(str(error))
        else:
            self.status.setText(summary)
        self.prompt.clear()
        if self.isVisible():
            QMessageBox.information(self, "Отчёт по импорту", summary)

    def show_reply(self, data):
        self.status.setText("Ответ ИИ получен.")
        session_id, prompt, mode = self.pending_exchange
        try:
            self.adopt_session(self.history.append(session_id, prompt, mode, data))
            self.refresh_sessions()
            self.render_session()
        except HistoryError as error:
            self.answer.appendPlainText(data["answer"])
            self.status.setText(str(error))
            return
        self.load_draft()
        self.refresh_proposals()
        if data.get("focus_ids"):
            self.points_focused.emit(list(data["focus_ids"]))

    def show_proposals(self, points, message_index=None):
        self.proposals = points
        self.proposed_actions = []
        self.proposal_message_index = message_index
        self.proposal_title.setText("Проверьте точки")
        self.proposal_details.setVisible(True)
        self.actions_summary.clear()
        self.actions_summary.hide()
        self.apply.setText("Добавить на карту")
        self.proposal_box.setVisible(bool(points))
        self.table.setRowCount(len(self.proposals))
        for row, point in enumerate(self.proposals):
            for col, field in enumerate(("name", "lat", "lng", "deep", "filters", "debit", "comments")):
                value = point.get(field)
                self.table.setItem(row, col, QTableWidgetItem("" if value is None else str(value)))
        self.table.resizeColumnsToContents()
        self.table.setVisible(self.proposal_details.isChecked())
        self.apply.setEnabled(self.worker is None and bool(points))

    def show_action_proposals(self, actions, message_index=None):
        self.proposals = []
        self.proposed_actions = list(actions)
        self.proposal_message_index = message_index
        self.proposal_title.setText(f"Проверьте изменения ({len(actions)})")
        self.proposal_details.setVisible(False)
        self.table.hide()
        lines = [f"• {action.get('summary') or action.get('type', 'действие')}" for action in actions[:20]]
        if len(actions) > 20:
            lines.append(f"… и ещё {len(actions) - 20}")
        self.actions_summary.setText("\n".join(lines))
        self.actions_summary.show()
        self.apply.setText("Применить изменения")
        self.proposal_box.setVisible(bool(actions))
        self.apply.setEnabled(self.worker is None and bool(actions))

    def toggle_proposal_details(self, checked):
        self.table.setVisible(checked)
        self.proposal_details.setText("Скрыть" if checked else "Показать")

    def save_points(self):
        if self.worker is not None:
            return
        if self.proposed_actions:
            actions = copy.deepcopy(self.proposed_actions)
            self.pending_application = (self.session_id, self.proposal_message_index)
            self.status.setText("Применяем изменения на карте…")
            self.start_request(lambda: self.api.ai_actions_apply(actions), self.actions_applied)
            return
        if self.proposals:
            points = list(self.proposals)
            self.pending_application = (self.session_id, self.proposal_message_index)
            self.start_request(lambda: self.api.import_points(points), self.saved)

    def actions_applied(self, result):
        session_id, message_index = self.pending_application or (self.session_id, self.proposal_message_index)
        self.pending_application = None
        self.clear_proposals()
        summary = result.get("summary") or "Изменения применены."
        focus_ids = list(result.get("focus_ids") or [])
        self.map_changed.emit(focus_ids)
        self.status.setText(summary)
        if session_id is None or message_index is None:
            self.answer.appendPlainText(summary)
            return
        try:
            self.history.mark_applied(session_id, len(focus_ids), message_index, note=summary)
            self.render_session()
        except HistoryError as error:
            self.answer.appendPlainText(f"{summary} {error}")

    def saved(self, points):
        session_id, message_index = self.pending_application or (self.session_id, self.proposal_message_index)
        self.pending_application = None
        self.clear_proposals()
        self.points_added.emit(points)
        if session_id is None or message_index is None:
            self.answer.appendPlainText(f"Добавлено точек: {len(points)}. Дубликаты пропущены.")
            return
        try:
            self.history.mark_applied(session_id, len(points), message_index)
            self.render_session()
        except HistoryError as error:
            self.answer.appendPlainText(f"Добавлено точек: {len(points)}. {error}")

    def reject(self):
        # A finite timeout keeps the thread alive safely until its request ends.
        if self.worker is None:
            if not self.save_draft() or not self.save_connection_settings() or not self.save_import_state():
                return
            self.settings_closing = True
            self.api_key.clear()
            super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
        else:
            if not self.save_draft() or not self.save_connection_settings() or not self.save_import_state():
                event.ignore()
                return
            self.settings_closing = True
            self.api_key.clear()
            super().closeEvent(event)
