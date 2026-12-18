"""Native assistant UI; all network operations run outside the GUI thread."""
from pathlib import Path
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QMessageBox, QTabWidget, QWidget, QFrame, QHeaderView, QFileDialog,
)
from api_client import ApiError
from assistant_history import AssistantHistory, HistoryError
from assistant_import_review import ImportReview, import_problem, import_summary
from config import DATA_DIR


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

    def __init__(self, api, parent=None, *, history_path=None):
        super().__init__(parent)
        self.api = api
        self.worker = None
        self.proposals = []
        self.attachment_paths = []
        self.import_prompt = ""
        self.history = AssistantHistory(history_path or DATA_DIR / "assistant_history.json")
        self.session_id = None
        self.pending_exchange = None
        self.setWindowTitle("Помощник карты")
        self.resize(760, 740)
        self.setMinimumSize(620, 560)
        self.setStyleSheet("""
            QDialog { background: #ffffff; color: #263e34; font-family: 'Segoe UI'; font-size: 13px; }
            QLabel { color: #718577; }
            QLabel#heading { color: #244c3c; font-size: 22px; font-weight: 600; }
            QLabel#status { color: #69937c; font-size: 11px; }
            QLabel#note { color: #8d9d90; font-size: 11px; }
            QTabWidget::pane { border: 0; border-top: 1px solid #e8eee8; top: -1px; }
            QTabBar::tab { background: transparent; padding: 12px 25px; color: #8a9b8e; border-bottom: 2px solid transparent; }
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
        self.new_session = QPushButton("+ Новый диалог")
        self.new_session.clicked.connect(self.start_session)
        header.addWidget(self.new_session)
        self.close_button = QPushButton("Закрыть")
        self.close_button.setObjectName("quiet")
        self.close_button.clicked.connect(self.reject)
        header.addWidget(self.close_button)
        layout.addLayout(header)

        self.tabs = QTabWidget()
        chat_page, history_page, settings_page = QWidget(), QWidget(), QWidget()
        self.tabs.addTab(chat_page, "Чат")
        self.tabs.addTab(history_page, "История")
        self.tabs.addTab(settings_page, "Настройки")
        layout.addWidget(self.tabs, 1)
        chat = QVBoxLayout(chat_page)
        chat.setContentsMargins(0, 16, 0, 0)
        chat.setSpacing(10)
        self.welcome = QWidget()
        welcome_layout = QVBoxLayout(self.welcome)
        welcome_layout.setContentsMargins(0, 8, 0, 8)
        welcome_title = QLabel("С чего начнём?")
        welcome_title.setStyleSheet("font-size: 25px; color: #315440; font-weight: 600;")
        welcome_layout.addWidget(welcome_title)
        welcome_layout.addWidget(QLabel("Помогу разобраться в скважинах и добавить новые точки на карту."))
        examples = QHBoxLayout()
        self.analyze_example = QPushButton("↗  Разобраться в данных")
        self.create_example = QPushButton("+  Добавить точки")
        self.analyze_example.clicked.connect(lambda: self.use_example(False))
        self.create_example.clicked.connect(lambda: self.use_example(True))
        examples.addWidget(self.analyze_example)
        examples.addWidget(self.create_example)
        welcome_layout.addLayout(examples)
        chat.addWidget(self.welcome)
        self.answer = QPlainTextEdit()
        self.answer.setObjectName("transcript")
        self.answer.setReadOnly(True)
        self.answer.setPlaceholderText("Здесь появится ответ помощника")
        chat.addWidget(self.answer, 1)

        self.proposal_box = QFrame()
        self.proposal_box.setObjectName("proposal")
        proposal_layout = QVBoxLayout(self.proposal_box)
        proposal_layout.addWidget(QLabel("✓  Проверьте точки перед добавлением"))
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Название", "Широта", "Долгота", "Глубина", "Фильтры", "Дебит", "Комментарий"])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setMaximumHeight(150)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        proposal_layout.addWidget(self.table)
        self.apply = QPushButton("Добавить на карту")
        self.apply.setObjectName("primary")
        self.apply.setEnabled(False)
        self.apply.clicked.connect(self.save_points)
        proposal_layout.addWidget(self.apply)
        self.proposal_box.hide()
        chat.addWidget(self.proposal_box)
        self.import_review = ImportReview(self)
        self.import_review.apply_requested.connect(self.apply_import)
        self.import_review.refresh_requested.connect(lambda: self.preview_import(repeat=True))
        self.import_review.cancel_requested.connect(self.cancel_import)
        chat.addWidget(self.import_review, 2)
        attachments = QHBoxLayout()
        self.attach_files = QPushButton("Прикрепить файлы или архив")
        self.attach_files.clicked.connect(self.choose_files)
        attachments.addWidget(self.attach_files)
        self.attachment_label = QLabel("")
        self.attachment_label.setWordWrap(True)
        attachments.addWidget(self.attachment_label, 1)
        self.remove_files = QPushButton("Убрать файлы")
        self.remove_files.clicked.connect(self.cancel_import)
        attachments.addWidget(self.remove_files)
        chat.addLayout(attachments)
        self.mode = QComboBox()
        self.mode.addItem("Анализ данных", "analyze")
        self.mode.addItem("Добавить точки", "create")
        self.mode.setMaximumWidth(210)
        chat.addWidget(self.mode)
        composer = QHBoxLayout()
        self.prompt = QPlainTextEdit()
        self.prompt.setAccessibleName("Сообщение")
        self.prompt.setPlaceholderText("Что хотите узнать о скважинах?")
        self.prompt.setFixedHeight(85)
        composer.addWidget(self.prompt, 1)
        self.send = QPushButton("Отправить ↑")
        self.send.setObjectName("primary")
        self.send.clicked.connect(self.ask)
        composer.addWidget(self.send)
        chat.addLayout(composer)
        caption = QLabel("CAR/GIS/LAS/GDDF и ZIP/RAR/7Z · до 100 точек / 24 MiB. С ключом ИИ текст выбранных замеров передаётся провайдеру.")
        caption.setWordWrap(True)
        caption.setObjectName("note")
        chat.addWidget(caption)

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

        settings = QVBoxLayout(settings_page)
        settings.setContentsMargins(0, 24, 0, 0)
        settings_title = QLabel("Настройки помощника")
        settings_title.setStyleSheet("font-size: 20px; color: #315440; font-weight: 600;")
        settings.addWidget(settings_title)
        settings.addWidget(QLabel("Подключите ИИ своим ключом или пользуйтесь демоверсией."))
        settings.addSpacing(14)
        settings.addWidget(QLabel("API-ключ"))
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("Вставьте свой API-ключ")
        settings.addWidget(self.api_key)
        settings.addWidget(QLabel("Модель"))
        self.model = QLineEdit()
        self.model.setPlaceholderText("Название модели у провайдера")
        settings.addWidget(self.model)
        self.provider = QLabel("")
        self.provider.setObjectName("note")
        self.provider.setWordWrap(True)
        settings.addWidget(self.provider)
        settings_note = QLabel("Пустой ключ включает деморежим. Ключ хранится только до закрытия помощника.")
        settings_note.setObjectName("note")
        settings_note.setWordWrap(True)
        settings.addWidget(settings_note)
        settings.addStretch()
        done = QPushButton("Готово")
        done.setObjectName("primary")
        done.clicked.connect(self.finish_settings)
        settings.addWidget(done)
        disclosure = QLabel("Ключ передаётся через сервер карты провайдеру. Запрос, переписка и выборка данных используются для ответа. Выбранные файлы разбираются сервером карты; с ключом ИИ текст замеров и уточнение передаются провайдеру. Без ключа работает локальный разбор.")
        disclosure.setObjectName("note")
        disclosure.setWordWrap(True)
        settings.addWidget(disclosure)
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.prompt.textChanged.connect(self.clear_proposals)
        self.api_key.textChanged.connect(self.credentials_changed)
        self.model.textChanged.connect(self.credentials_changed)
        self.sessions.currentIndexChanged.connect(self.select_session)
        self.refresh_sessions()
        if self.history.error:
            self.answer.setPlainText(self.history.error)
        self.start_request(self.api.ai_status, self.show_status)

    def use_example(self, create):
        self.mode.setCurrentIndex(1 if create else 0)
        self.prompt.setPlainText(("Добавь скважину «Новая» в точке 59.93, 30.34, глубина 120 м." if self.api_key.text().strip() else "Скважина 1;59.93;30.34;120") if create else "Сделай сводку по скважинам и укажи, каких данных не хватает.")
        self.prompt.setFocus()

    def change_mode(self):
        self.clear_proposals()
        self.prompt.setPlaceholderText("Что хотите узнать о скважинах?" if self.mode.currentData() == "analyze" else "Название, координаты и данные скважины. Демо: Скважина 1;59.93;30.34;120")

    def finish_settings(self):
        if self.api_key.text().strip() and not self.model.text().strip():
            self.model.setFocus()
            self.status.setText("Укажите модель ИИ.")
            return
        self.tabs.setCurrentIndex(0)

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
        self.cancel_import()
        self.session_id = self.sessions.currentData()
        self.prompt.clear()
        self.render_session()
        self.tabs.setCurrentIndex(0)
        self.busy(self.worker is not None)

    def render_session(self):
        self.clear_proposals()
        session = self.history.get(self.session_id)
        self.welcome.setVisible(session is None)
        if not session:
            self.answer.clear()
            return
        self.answer.setPlainText("\n\n".join(("Вы: " if m["role"] == "user" else "Помощник: ") + m["content"] for m in session["messages"]))
        self.answer.moveCursor(self.answer.textCursor().End)
        if session["messages"]:
            last = session["messages"][-1]
            if last.get("mode") in {"create", "analyze"}:
                self.mode.setCurrentIndex(1 if last["mode"] == "create" else 0)
            if last["role"] == "assistant" and not last.get("applied"):
                self.show_proposals(last.get("points", []))

    def remove_session(self):
        if self.session_id is None or QMessageBox.question(self, "Удалить сессию", "Удалить выбранную сессию без возможности восстановления? Точки карты сохранятся.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.change_history(lambda: self.history.delete(self.session_id))

    def remove_history(self):
        if QMessageBox.question(self, "Очистить историю", "Удалить всю историю переписки на этом устройстве без возможности восстановления? Точки карты сохранятся.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.change_history(self.history.clear)

    def change_history(self, operation):
        try:
            operation()
        except HistoryError as error:
            self.answer.appendPlainText(str(error))
            return
        self.session_id = None
        self.refresh_sessions()
        self.select_session()

    def clear_proposals(self):
        self.proposals = []
        self.table.setRowCount(0)
        self.proposal_box.hide()
        self.apply.setEnabled(False)

    def busy(self, value):
        for widget in (self.attach_files, self.remove_files, self.import_review):
            widget.setEnabled(not value)
        for widget in (self.send, self.mode, self.prompt, self.close_button, self.api_key, self.model, self.sessions, self.new_session, self.analyze_example, self.create_example):
            widget.setEnabled(not value)
        self.send.setEnabled(not value and not self.history.error)
        self.delete_session.setEnabled(not value and self.session_id is not None)
        self.clear_history.setEnabled(not value and bool(self.history.sessions or self.history.error))
        self.apply.setEnabled(not value and bool(self.proposals))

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
        self.render_session()
        self.clear_proposals()
        self.answer.appendPlainText(message)

    def request_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.busy(False)

    def show_status(self, data):
        self.model.setText(data.get("model", ""))
        self.provider.setText(f"Провайдер: {data.get('provider', '')}")
        self.status.setText("Деморежим · Можно начать без API-ключа")

    def credentials_changed(self):
        self.clear_proposals()
        self.status.setText("ИИ включён" if self.api_key.text().strip() else "Деморежим · Можно начать без API-ключа")

    def ask(self):
        if self.attachment_paths:
            self.preview_import()
            return
        prompt = self.prompt.toPlainText().strip()
        if not prompt:
            self.answer.setPlainText("Введите запрос.")
            return
        mode = self.mode.currentData()
        api_key = self.api_key.text().strip()
        model = self.model.text().strip()
        if api_key and not model:
            self.answer.setPlainText("Укажите модель ИИ.")
            self.tabs.setCurrentIndex(2)
            self.model.setFocus()
            return
        history = self.history.context(self.session_id)
        self.pending_exchange = (self.session_id, prompt, mode)
        self.clear_proposals()
        self.answer.appendPlainText("Обработка запроса…")
        self.start_request(lambda: self.api.ai_chat(prompt, mode, api_key=api_key, model=model, history=history), self.show_reply)

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Файлы для создания точек", "", "Замеры и архивы (*.car *.gis *.las *.gddf *.zip *.rar *.7z);;Архивы (*.zip *.rar *.7z);;Все файлы (*)")
        if paths:
            self.attachment_paths = paths
            self.attachment_label.setText(", ".join(Path(path).name for path in paths))
            self.import_review.clear()
            self.clear_proposals()
            self.mode.setCurrentIndex(1)

    def cancel_import(self):
        self.attachment_paths = []
        self.attachment_label.clear()
        self.import_review.clear()

    def preview_import(self, repeat=False):
        if repeat and self.import_review.plan:
            plan = self.import_review.plan
            self.start_request(lambda: self.api.ai_import_review(plan), self.import_review.show_plan)
            return
        if self.history.error:
            self.answer.appendPlainText(self.history.error)
            return
        key, model = self.api_key.text().strip(), self.model.text().strip()
        if key and not model:
            self.tabs.setCurrentIndex(2)
            self.model.setFocus()
            self.answer.appendPlainText("Укажите модель ИИ.")
            return
        if not repeat:
            self.import_prompt = self.prompt.toPlainText().strip()
        paths = list(self.attachment_paths)
        def show(plan):
            if not repeat:
                text = "Импорт файлов: " + ", ".join(Path(path).name for path in paths)
                if self.import_prompt:
                    text += "\n" + self.import_prompt
                try:
                    self.session_id = self.history.append(self.session_id, text, "create", {"answer": f"Разобрано точек: {len(plan['rows'])}. Решения и содержимое файлов доступны до закрытия диалога; для продолжения позже выберите файлы заново.", "points": [], "demo": not key})
                    self.refresh_sessions()
                    self.render_session()
                except HistoryError as error:
                    self.answer.appendPlainText(str(error))
            self.clear_proposals()
            self.import_review.show_plan(plan)
        self.start_request(lambda: self.api.ai_import_preview(paths, prompt=self.import_prompt, api_key=key, model=model), show)

    def apply_import(self):
        plan = self.import_review.plan
        if not plan or import_problem(plan):
            return
        self.start_request(lambda: self.api.ai_import_apply(plan), self.import_saved)

    def import_saved(self, result):
        self.cancel_import()
        self.points_added.emit(result["points"])
        summary = import_summary(result)
        try:
            self.session_id = self.history.append(self.session_id, "Подтверждён импорт файлов.", "create", {"answer": summary, "points": [], "demo": not self.api_key.text().strip()})
            self.refresh_sessions()
            self.render_session()
        except HistoryError as error:
            self.answer.appendPlainText(str(error))
        self.answer.appendPlainText(summary)
        self.prompt.clear()

    def show_reply(self, data):
        self.status.setText("Деморежим — локальная обработка." if data["demo"] else "Ответ ИИ получен.")
        session_id, prompt, mode = self.pending_exchange
        try:
            self.session_id = self.history.append(session_id, prompt, mode, data)
            self.refresh_sessions()
            self.render_session()
        except HistoryError as error:
            self.answer.setPlainText(data["answer"] + "\n\n" + str(error))
        self.prompt.clear()
        self.show_proposals(data["points"])

    def show_proposals(self, points):
        self.proposals = points
        self.proposal_box.setVisible(bool(points))
        self.table.setRowCount(len(self.proposals))
        for row, point in enumerate(self.proposals):
            for col, field in enumerate(("name", "lat", "lng", "deep", "filters", "debit", "comments")):
                value = point.get(field)
                self.table.setItem(row, col, QTableWidgetItem("" if value is None else str(value)))
        self.table.resizeColumnsToContents()

    def save_points(self):
        if self.proposals:
            points = list(self.proposals)
            self.start_request(lambda: self.api.import_points(points), self.saved)

    def saved(self, points):
        self.clear_proposals()
        self.points_added.emit(points)
        if self.session_id is None:
            self.answer.appendPlainText(f"Добавлено точек: {len(points)}. Дубликаты пропущены.")
            return
        try:
            self.history.mark_applied(self.session_id, len(points))
            self.render_session()
        except HistoryError as error:
            self.answer.appendPlainText(f"Добавлено точек: {len(points)}. {error}")

    def reject(self):
        # A finite timeout keeps the thread alive safely until its request ends.
        if self.worker is None:
            self.api_key.clear()
            super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
        else:
            self.api_key.clear()
            super().closeEvent(event)
