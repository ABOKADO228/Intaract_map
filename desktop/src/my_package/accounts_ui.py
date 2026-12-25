"""Login and server-owned account management. Password work runs outside the UI thread."""
from pathlib import Path
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout,
                            QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
                            QRadioButton, QSizePolicy, QVBoxLayout, QWidget)
from api_client import ApiClient, ApiUnavailable
from client_settings import normalize_server_url, save_settings, load_settings
from config import SETTINGS_PATH, RESOURCES_DIR


class AccountTask(QThread):
    result = pyqtSignal(object, str)

    def __init__(self, action, parent):
        super().__init__(parent)
        self.action = action

    def run(self):
        try:
            self.result.emit(self.action(), "")
        except Exception as error:
            self.result.emit(None, str(error))


def password_field():
    field = QLineEdit()
    field.setEchoMode(QLineEdit.Password)
    return field


class LoginDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = dict(settings)
        self.api = None
        self.worker = None
        self.setWindowTitle("Вход в BurMap")
        self.resize(520, 700)
        self.setMinimumWidth(440)
        self.setStyleSheet("""
            QDialog {background:#f0f5f2;}
            QWidget {font:13px 'Segoe UI'; color:#243d35;}
            QFrame#loginCard {background:white; border:1px solid #dfe9e3; border-radius:20px;}
            QLabel {background:transparent; border:0;}
            QLabel#brand {color:#247663; font-size:12px; font-weight:700; letter-spacing:2px;}
            QLabel#title {font-size:26px; font-weight:600; color:#1e3c30;}
            QLabel#subtitle, QLabel#roleHint {color:#73867c;}
            QLabel#status {color:#b24c40;}
            QFrame#roleSelector {background:#edf3ef; border:0; border-radius:12px;}
            QRadioButton {padding:10px 6px; border-radius:8px; color:#688074; font-weight:600; background:transparent;}
            QRadioButton::indicator {width:0; height:0;}
            QRadioButton:checked {background:#247663; color:white;}
            QRadioButton:focus {border:1px solid #83b9a2;}
            QLineEdit {background:#fbfdfb; padding:11px 12px; border:1px solid #d9e5dd; border-radius:9px; selection-background-color:#247663;}
            QLineEdit:focus {border:1px solid #247663; background:white;}
            QLineEdit:disabled {color:#8a9b91; background:#f4f7f4;}
            QCheckBox {spacing:8px; color:#637a6b; background:transparent;}
            QCheckBox::indicator {width:16px; height:16px; border:1px solid #c5d6ca; border-radius:4px; background:white;}
            QCheckBox::indicator:checked {background:#247663; border-color:#247663;}
            QPushButton {padding:12px; border:0; border-radius:10px; background:#247663; color:white; font-weight:600;}
            QPushButton:hover {background:#1b6453;}
            QPushButton:disabled {background:#9cbbb0;}
            QPushButton#resume {background:#edf5ef; color:#247663;}
        """ + 'QCheckBox::indicator:checked {image:url("' + (Path(RESOURCES_DIR) / "assets/checkmark.svg").as_posix() + '");}')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.addStretch()
        card = QFrame()
        card.setObjectName("loginCard")
        content = QVBoxLayout(card)
        content.setContentsMargins(28, 28, 28, 28)
        content.setSpacing(12)
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(12)
        mark = QLabel()
        mark.setFixedSize(44, 44)
        mark.setAlignment(Qt.AlignCenter)
        mark.setPixmap(QIcon(str(Path(RESOURCES_DIR) / "assets" / "ico.ico")).pixmap(44, 44))
        header_row.addWidget(mark)
        header_text = QVBoxLayout()
        header_text.setContentsMargins(0, 0, 0, 0)
        header_text.setSpacing(2)
        for text, name in [("BurMap", "brand"), ("Вход в приложение", "title")]:
            label = QLabel(text)
            label.setObjectName(name)
            label.setWordWrap(True)
            header_text.addWidget(label)
        header_row.addLayout(header_text, 1)
        content.addLayout(header_row)
        subtitle = QLabel("Подключитесь к своей рабочей карте")
        subtitle.setObjectName("subtitle")
        subtitle.setWordWrap(True)
        content.addWidget(subtitle)
        self.role_selector = QFrame()
        self.role_selector.setObjectName("roleSelector")
        roles = QHBoxLayout(self.role_selector)
        roles.setContentsMargins(4, 4, 4, 4)
        roles.setSpacing(4)
        self.mode = QButtonGroup(self)
        self.staff_mode = QRadioButton("Сотрудник")
        self.admin_mode = QRadioButton("Администратор")
        for index, button in enumerate((self.staff_mode, self.admin_mode)):
            self.mode.addButton(button, index)
            button.setCursor(Qt.PointingHandCursor)
            roles.addWidget(button, 1)
        self.staff_mode.setChecked(True)
        content.addWidget(self.role_selector)
        self.role_hint = QLabel("Используйте логин и пароль, выданные администратором.")
        self.role_hint.setObjectName("roleHint")
        self.role_hint.setWordWrap(True)
        content.addWidget(self.role_hint)
        self.fields = QWidget()
        form = QVBoxLayout(self.fields)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(14)
        self.url = QLineEdit(settings["server_url"])
        self.url.setPlaceholderText("https://map.example.ru")
        self.login = QLineEdit()
        self.login.setPlaceholderText("Ваш логин")
        self.login_label = QLabel("Логин")
        self.password = password_field()
        self.password.setPlaceholderText("Введите пароль")
        self.password_label = QLabel("Пароль пользователя")
        for label, field in [(QLabel("Адрес сервера"), self.url), (self.login_label, self.login), (self.password_label, self.password)]:
            row = QWidget()
            column = QVBoxLayout(row)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(6)
            label.setBuddy(field)
            column.addWidget(label)
            column.addWidget(field)
            form.addWidget(row)
            if field is self.login:
                self.login_row = row
        content.addWidget(self.fields)
        self.mode.buttonClicked[int].connect(self.change_mode)
        self.remember = QCheckBox("Сохранить вход на этом устройстве")
        self.remember.setChecked(settings.get("remember_keys", False))
        content.addWidget(self.remember)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        content.addWidget(self.status)
        self.button = QPushButton("Войти")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setDefault(True)
        self.button.clicked.connect(self.sign_in)
        content.addWidget(self.button)
        self.resume_button = None
        if settings.get("server_token", "").startswith("session."):
            self.resume_button = QPushButton("Продолжить работу")
            self.resume_button.setObjectName("resume")
            self.resume_button.clicked.connect(self.resume_session)
            content.addWidget(self.resume_button)
        layout.addWidget(card)
        layout.addStretch()

    def selected_mode(self):
        return "internal" if self.mode.checkedId() == 1 else "user"

    def set_busy(self, busy):
        for widget in (self.fields, self.role_selector, self.remember, self.button, self.resume_button):
            if widget is not None:
                widget.setEnabled(not busy)
        self.button.setText("Входим…" if busy else "Войти")

    def resume_session(self):
        if self.worker is not None:
            return
        api = ApiClient(self.settings["server_url"], token=self.settings["server_token"])
        def resume():
            try:
                return api.request("GET", "/auth/me")
            except ApiUnavailable:
                if isinstance(self.settings.get("user"), dict):
                    return self.settings["user"]
                raise
        self.worker = AccountTask(resume, self)
        def result(value, error):
            if error:
                self.status.setText(error)
            else:
                api.identity = value
                self.api = api
        self.worker.result.connect(result)
        self.worker.finished.connect(self.finished_login)
        self.set_busy(True)
        self.worker.start()

    def change_mode(self, _index=None):
        internal = self.selected_mode() == "internal"
        self.login.setEnabled(not internal)
        self.login_row.setVisible(not internal)
        self.password.clear()
        self.password_label.setText("Пароль сервера" if internal else "Пароль пользователя")
        self.role_hint.setText("Для входа нужен только адрес и пароль сервера." if internal else "Используйте логин и пароль, выданные администратором.")
        self.status.clear()

    def sign_in(self):
        if self.worker is not None:
            return
        try:
            url = normalize_server_url(self.url.text())
            if not self.password.text() or (self.selected_mode() == "user" and not self.login.text().strip()):
                raise ValueError("Заполните учётные данные.")
        except ValueError as error:
            self.status.setText(str(error))
            return
        api = ApiClient(url, token="login")
        mode, login, password = self.selected_mode(), self.login.text(), self.password.text()
        self.set_busy(True)
        self.status.clear()
        self.worker = AccountTask(lambda: api.login(mode, login, password), self)
        def result(value, error):
            if error:
                self.status.setText(error)
            else:
                try:
                    self.settings.update(server_url=url, server_token=api.token, user=api.identity, remember_keys=self.remember.isChecked())
                    save_settings(SETTINGS_PATH, self.settings)
                    self.api = api
                except (OSError, ValueError) as exc:
                    self.status.setText(str(exc))
        self.worker.result.connect(result)
        self.worker.finished.connect(self.finished_login)
        self.worker.start()

    def finished_login(self):
        self.worker.deleteLater()
        self.worker = None
        self.set_busy(False)
        if self.api is not None:
            self.password.clear()
            self.accept()

    def reject(self):
        if self.worker is None:
            super().reject()


ACCOUNT_STYLE = """
    QWidget#accountPage, QWidget#accountBody { background: #f4f7f5; }
    QDialog#accountDialog { background: white; }
    QWidget { font: 13px 'Segoe UI'; color: #263e34; }
    QLabel { background: transparent; border: 0; }
    QLabel[textStyle="eyebrow"] { color: #7a8c81; font-size: 10px; font-weight: 600; letter-spacing: 1.6px; }
    QLabel[textStyle="title"] { font-size: 28px; font-weight: 600; color: #203d31; }
    QLabel[textStyle="subtitle"] { color: #77887d; font-size: 12px; }
    QLabel[textStyle="section"] { font-size: 17px; font-weight: 600; }
    QLabel[textStyle="field"] { color: #526b5b; font-size: 12px; font-weight: 600; }
    QLabel[textStyle="count"] { background: #e6eee8; color: #5e7a68; border-radius: 7px; padding: 3px 9px; font-size: 12px; }
    QLabel#accountStatus { background: #fbefec; color: #a2493d; border: 1px solid #efd8d2; border-radius: 8px; padding: 9px 12px; }
    QLabel#accountStatus[tone="loading"] { background: #eaf2ed; color: #567461; border-color: #dce8df; }
    QFrame#accountSurface { background: white; border: 1px solid #dfe8e1; border-radius: 12px; }
    QWidget#userRows { background: white; }
    QFrame#userRow { background: white; border: 0; border-top: 1px solid #edf1ed; }
    QLabel#userAvatar { background: #edf3ee; color: #49765d; border-radius: 18px; font-size: 15px; font-weight: 600; }
    QLabel#userName { font-size: 13px; font-weight: 600; }
    QLabel#roleBadge { background: #f0f3f0; color: #6a7c6e; border-radius: 7px; padding: 5px 9px; font-size: 11px; }
    QLabel#roleBadge[admin="true"] { background: #e8f2ed; color: #27725b; }
    QLabel[textStyle="column"] { font-size: 10px; color: #8a9b8e; font-weight: 600; letter-spacing: 1px; }
    QPushButton { background: white; border: 1px solid #dce6de; border-radius: 8px; padding: 8px 14px; color: #456352; }
    QPushButton:hover { background: #f0f5f0; border-color: #abc8b4; }
    QPushButton:focus { border-color: #247663; }
    QPushButton:disabled { color: #a0afa5; background: #f4f7f4; }
    QPushButton#primary { background: #247663; color: white; border-color: #247663; font-weight: 600; }
    QPushButton#primary:hover { background: #1b6453; }
    QPushButton#danger { color: #aa5a50; border-color: transparent; background: transparent; }
    QPushButton#danger:hover { color: #a13d32; background: #fbefec; border-color: #efd8d2; }
    QLineEdit, QComboBox { background: white; color: #304c3c; border: 1px solid #dbe5dd; border-radius: 8px; padding: 9px 12px; selection-background-color: #cfe6d7; }
    QLineEdit:focus, QComboBox:focus { border-color: #4a947b; }
    QComboBox { padding-right: 32px; }
    QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 30px; border: 0; }
    QComboBox QAbstractItemView { background: white; color: #304c3c; border: 1px solid #dbe5dd; selection-background-color: #e8f2eb; selection-color: #24533c; padding: 5px; }
    QScrollArea { background: transparent; border: 0; }
    QScrollBar:vertical { width: 7px; background: transparent; }
    QScrollBar::handle:vertical { background: #d4dfd5; border-radius: 3px; min-height: 28px; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
""" + 'QComboBox::down-arrow {image:url("' + (Path(RESOURCES_DIR) / "assets/chevron-down.svg").as_posix() + '"); width:14px; height:14px;}'


def account_text(text, style):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setProperty("textStyle", style)
    return label


def account_field(layout, title, field):
    label = account_text(title, "field")
    label.setBuddy(field)
    layout.addWidget(label)
    field.setMinimumHeight(40)
    layout.addWidget(field)
    layout.addSpacing(6)


class AccountStatus(QLabel):
    def __init__(self):
        super().__init__()
        self.setObjectName("accountStatus")
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.hide()

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))


class UserNameLabel(QLabel):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.setObjectName("userName")
        self.setTextFormat(Qt.PlainText)
        self.setToolTip(name)
        self.setAccessibleName(name)
        self.setMinimumWidth(90)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(name)

    def resizeEvent(self, event):
        self.setText(self.fontMetrics().elidedText(self.name, Qt.ElideRight, self.width()))
        super().resizeEvent(event)


class AccountPanel(QWidget):
    session_ended = pyqtSignal()
    identity_changed = pyqtSignal()

    def __init__(self, api, parent=None, *, scrollable=False):
        super().__init__(parent)
        self.api, self.worker = api, None
        self.setObjectName("accountPage")
        self.setStyleSheet(ACCOUNT_STYLE)
        if scrollable:
            page_layout = QVBoxLayout(self)
            page_layout.setContentsMargins(0, 0, 0, 0)
            self.page_scroll = QScrollArea()
            self.page_scroll.setWidgetResizable(True)
            self.page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            body = QWidget()
            body.setObjectName("accountBody")
            self.page_scroll.setWidget(body)
            page_layout.addWidget(self.page_scroll)
        else:
            body = self
        outer = QHBoxLayout(body)
        outer.setContentsMargins(28, 26, 28, 24)
        outer.setAlignment(Qt.AlignHCenter)
        content = QWidget()
        content.setMaximumWidth(1080)
        self.content = QVBoxLayout(content)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(18)
        outer.addWidget(content, 1)
        self.status = AccountStatus()

    def page_heading(self, title, description, section):
        heading = QHBoxLayout()
        heading.setSpacing(16)
        titles = QVBoxLayout()
        titles.setSpacing(5)
        titles.addWidget(account_text(section, "eyebrow"))
        title_line = QHBoxLayout()
        title_line.setSpacing(10)
        title_line.addWidget(account_text(title, "title"))
        self.count_label = account_text("0", "count")
        self.count_label.setVisible(False)
        title_line.addWidget(self.count_label, 0, Qt.AlignVCenter)
        title_line.addStretch()
        titles.addLayout(title_line)
        subtitle = account_text(description, "subtitle")
        subtitle.setWordWrap(True)
        titles.addWidget(subtitle)
        heading.addLayout(titles, 1)
        self.content.addLayout(heading)
        self.content.addWidget(self.status)
        return heading

    def surface(self, maximum_width=720):
        card = QFrame()
        card.setObjectName("accountSurface")
        card.setMaximumWidth(maximum_width)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(26, 24, 26, 24)
        layout.setSpacing(10)
        self.content.addWidget(card, 0, Qt.AlignLeft)
        # Left alignment should retain a useful width even before the page is shown.
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        card.setMinimumWidth(min(620, maximum_width))
        return layout

    def connection_note(self):
        note = account_text(self.api.base_url, "subtitle")
        note.setWordWrap(True)
        self.content.addWidget(note)

    def run(self, action, after=None, on_error=None):
        if self.worker is not None:
            return
        self.setEnabled(False)
        self.status.setProperty("tone", "loading")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText("Выполняется запрос…")
        self.worker = AccountTask(action, self)
        def result(value, error):
            self.status.setProperty("tone", "error")
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
            self.status.setText(error)
            try:
                if error and on_error:
                    on_error(error)
                if not error and after:
                    after(value)
            except Exception as exc:
                self.status.setText("Не удалось отобразить результат: " + str(exc))
            self.identity_changed.emit()
        self.worker.result.connect(result)
        self.worker.finished.connect(self.task_finished)
        self.worker.start()

    def task_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.setEnabled(True)
        if getattr(self.api, "auth_failed", False):
            self.session_ended.emit()


class UserEditor(QDialog):
    def __init__(self, owner, user=None):
        super().__init__(owner)
        self.owner, self.user = owner, user
        self.setObjectName("accountDialog")
        self.setStyleSheet(ACCOUNT_STYLE)
        self.setWindowTitle("Изменить пользователя" if user else "Новый пользователь")
        self.setWindowModality(Qt.WindowModal)
        self.resize(490, 510)
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(10)
        layout.addWidget(account_text("УЧЁТНАЯ ЗАПИСЬ", "eyebrow"))
        layout.addWidget(account_text(self.windowTitle(), "title"))
        hint = account_text("Данные для входа и уровень доступа к рабочей карте.", "subtitle")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addSpacing(8)
        self.login = QLineEdit(user["login"] if user else "")
        self.login.setPlaceholderText("Например, ivan.petrov")
        self.password = password_field()
        self.password.setPlaceholderText("Оставьте пустым, чтобы сохранить пароль" if user else "Пароль для первого входа")
        self.role = QComboBox()
        self.role.addItem("Сотрудник", "worker")
        self.role.addItem("Администратор", "admin")
        self.role.setCurrentIndex(1 if user and user["role"] == "admin" else 0)
        account_field(layout, "Логин", self.login)
        account_field(layout, "Новый пароль" if user else "Пароль", self.password)
        account_field(layout, "Роль", self.role)
        self.role_hint = account_text("", "subtitle")
        self.role_hint.setWordWrap(True)
        layout.addWidget(self.role_hint)
        self.role.currentIndexChanged.connect(self.update_role_hint)
        self.update_role_hint()
        if user:
            note = account_text("Смена пароля завершит все активные сеансы пользователя.", "subtitle")
            note.setWordWrap(True)
            layout.addWidget(note)
        self.status = AccountStatus()
        layout.addWidget(self.status)
        layout.addStretch()
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        self.save = QPushButton("Сохранить" if user else "Создать пользователя")
        self.save.setObjectName("primary")
        self.save.setDefault(True)
        self.save.clicked.connect(self.submit)
        actions.addWidget(cancel)
        actions.addWidget(self.save)
        layout.addLayout(actions)

    def update_role_hint(self):
        self.role_hint.setText("Работа с картой и точками." if self.role.currentData() == "worker" else "Работа с картой, управление пользователями и их доступом.")

    def submit(self):
        if self.owner.worker is not None:
            return
        payload = {"login": self.login.text().strip(), "role": self.role.currentData()}
        if not payload["login"] or (not self.user and not self.password.text()):
            self.status.setText("Введите логин и пароль." if not self.user else "Введите логин пользователя.")
            return
        if self.password.text():
            payload["password"] = self.password.text()
        def action():
            if self.user:
                self.owner.api.request("PUT", "/auth/users/" + self.user["id"], payload=payload)
            else:
                self.owner.api.request("POST", "/auth/users", payload=payload)
            return self.owner.fetch_users()
        def after(users):
            self.password.clear()
            self.owner.show_users(users)
            self.accept()
        self.status.setText("")
        self.owner.run(action, after, self.status.setText)

    def reject(self):
        if self.owner.worker is None:
            self.password.clear()
            super().reject()


class UsersTab(AccountPanel):
    def __init__(self, api, parent=None):
        super().__init__(api, parent)
        self.users = []
        self.user_editor = None
        heading = self.page_heading("Пользователи", "Учётные записи и права доступа к рабочей карте.", "АДМИНИСТРИРОВАНИЕ")
        self.refresh = QPushButton("Обновить")
        self.refresh.clicked.connect(self.load_users)
        heading.addWidget(self.refresh, 0, Qt.AlignVCenter)
        self.create_button = QPushButton("Новый пользователь")
        self.create_button.setObjectName("primary")
        self.create_button.clicked.connect(self.create_user)
        heading.addWidget(self.create_button, 0, Qt.AlignVCenter)
        tools = QHBoxLayout()
        tools.setSpacing(12)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Поиск по логину…")
        self.query.setAccessibleName("Поиск пользователей")
        self.query.setClearButtonEnabled(True)
        self.query.setMaximumWidth(380)
        self.query.setMinimumHeight(40)
        tools.addWidget(self.query, 1)
        self.role_filter = QComboBox()
        self.role_filter.setAccessibleName("Фильтр пользователей по роли")
        for title, value in [("Все роли", ""), ("Сотрудники", "worker"), ("Администраторы", "admin")]:
            self.role_filter.addItem(title, value)
        self.role_filter.setFixedWidth(190)
        self.role_filter.setMinimumHeight(40)
        tools.addWidget(self.role_filter)
        tools.addStretch()
        self.result_count = account_text("", "subtitle")
        tools.addWidget(self.result_count)
        self.content.addLayout(tools)
        self.card = QFrame()
        self.card.setObjectName("accountSurface")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(1, 1, 1, 10)
        card_layout.setSpacing(0)
        columns = QHBoxLayout()
        columns.setContentsMargins(20, 14, 20, 14)
        columns.setSpacing(12)
        columns.addWidget(account_text("ПОЛЬЗОВАТЕЛЬ", "column"), 1)
        role_label = account_text("РОЛЬ", "column")
        role_label.setFixedWidth(154)
        columns.addWidget(role_label)
        action_label = account_text("ДЕЙСТВИЯ", "column")
        action_label.setFixedWidth(192)
        columns.addWidget(action_label)
        card_layout.addLayout(columns)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rows = QWidget()
        self.rows.setObjectName("userRows")
        self.rows_layout = QVBoxLayout(self.rows)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(0)
        self.rows_layout.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.rows)
        card_layout.addWidget(self.scroll, 1)
        self.content.addWidget(self.card, 1)
        note = account_text("Удаление пользователя завершает все его активные сеансы.", "subtitle")
        note.setWordWrap(True)
        self.content.addWidget(note)
        self.content.addStretch(1)
        self.query.textChanged.connect(self.render_users)
        self.role_filter.currentIndexChanged.connect(self.render_users)
        self.render_users()

    def load_users(self):
        self.run(self.fetch_users, self.show_users)

    def fetch_users(self):
        self.api.identity = self.api.request("GET", "/auth/me")
        try:
            settings = load_settings(SETTINGS_PATH)
            if settings.get("server_url") == self.api.base_url and settings.get("server_token") == self.api.token:
                settings["user"] = self.api.identity
                save_settings(SETTINGS_PATH, settings)
        except (OSError, ValueError):
            pass
        if self.api.identity.get("role") != "admin":
            return []
        users = self.api.request("GET", "/auth/users")
        if not isinstance(users, list) or any(not isinstance(user, dict) or
                not all(isinstance(user.get(key), str) for key in ("id", "login", "role")) or
                user["role"] not in ("worker", "admin") for user in users):
            raise ValueError("Сервер вернул некорректный список пользователей.")
        return users

    def show_users(self, users):
        self.users = users
        self.render_users()

    def render_users(self):
        while self.rows_layout.count():
            widget = self.rows_layout.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        query, role = self.query.text().casefold().strip(), self.role_filter.currentData()
        users = sorted((u for u in self.users if query in u["login"].casefold() and (not role or u["role"] == role)), key=lambda u: u["login"].casefold())
        self.count_label.setText(str(len(self.users)))
        self.count_label.setVisible(True)
        self.result_count.setText(f"Найдено: {len(users)} из {len(self.users)}" if query or role else f"Всего: {len(users)}")
        self.card.setMinimumHeight(164)
        self.card.setMaximumHeight(56 + min(456, max(108, len(users) * 76)))
        if not users:
            note = account_text("Пользователи не найдены. Измените условия поиска." if self.users else "Пока нет пользователей. Создайте первую учётную запись.", "subtitle")
            note.setWordWrap(True)
            note.setAlignment(Qt.AlignCenter)
            note.setMinimumHeight(108)
            self.rows_layout.addWidget(note)
        for user in users:
            row = QFrame()
            row.setObjectName("userRow")
            row.setFixedHeight(76)
            line = QHBoxLayout(row)
            line.setContentsMargins(20, 12, 20, 12)
            line.setSpacing(12)
            identity = QHBoxLayout()
            identity.setSpacing(12)
            avatar = QLabel(user["login"][:1].upper())
            avatar.setTextFormat(Qt.PlainText)
            avatar.setObjectName("userAvatar")
            avatar.setAlignment(Qt.AlignCenter)
            avatar.setFixedSize(36, 36)
            identity.addWidget(avatar)
            name = UserNameLabel(user["login"])
            identity.addWidget(name, 1)
            line.addLayout(identity, 1)
            role_cell = QWidget()
            role_cell.setFixedWidth(154)
            role_layout = QHBoxLayout(role_cell)
            role_layout.setContentsMargins(0, 0, 0, 0)
            badge = QLabel("Администратор" if user["role"] == "admin" else "Сотрудник")
            badge.setObjectName("roleBadge")
            badge.setProperty("admin", user["role"] == "admin")
            role_layout.addWidget(badge, 0, Qt.AlignVCenter)
            role_layout.addStretch()
            line.addWidget(role_cell)
            edit = QPushButton("Изменить")
            edit.setFixedWidth(96)
            edit.setAccessibleName("Изменить пользователя " + user["login"])
            edit.clicked.connect(lambda _, u=user: self.edit_user(u))
            line.addWidget(edit)
            delete = QPushButton("Удалить")
            delete.setObjectName("danger")
            delete.setFixedWidth(84)
            delete.setAccessibleName("Удалить пользователя " + user["login"])
            delete.clicked.connect(lambda _, u=user: self.delete_user(u))
            line.addWidget(delete)
            self.rows_layout.addWidget(row)

    def set_role(self, user_id, role):
        def action():
            self.api.request("PUT", "/auth/users/" + user_id, payload={"role": role})
            return self.fetch_users()
        self.run(action, self.show_users, lambda _: self.show_users(self.users))

    def create_user(self):
        self.open_editor()

    def open_editor(self, user=None):
        if self.user_editor is not None:
            self.user_editor.raise_()
            self.user_editor.activateWindow()
            return
        editor = UserEditor(self, user)
        self.user_editor = editor
        def closed():
            self.user_editor = None
            editor.deleteLater()
        editor.finished.connect(closed)
        editor.open()

    def delete_user(self, user):
        if QMessageBox.question(self, "Удалить пользователя", f"Удалить {user['login']} и завершить все его сессии?") != QMessageBox.Yes:
            return
        def action():
            self.api.request("DELETE", "/auth/users/" + user["id"])
            return self.fetch_users()
        self.run(action, self.show_users)

    def edit_user(self, user):
        self.open_editor(user)


class ServerSettingsTab(AccountPanel):
    def __init__(self, api, parent=None):
        super().__init__(api, parent, scrollable=True)
        self.page_heading("Настройки сервера", "Подключение и управление доступом администратора.", "АДМИНИСТРИРОВАНИЕ")
        self.connection_note()
        card = self.surface()
        card.addWidget(account_text("Пароль сервера", "section"))
        if api.identity.get("internal"):
            note = account_text("Используется для входа в качестве администратора сервера.", "subtitle")
            note.setWordWrap(True)
            card.addWidget(note)
            card.addSpacing(8)
            self.current, self.new = password_field(), password_field()
            self.current.setPlaceholderText("Введите действующий пароль")
            self.new.setPlaceholderText("Введите новый пароль")
            account_field(card, "Текущий пароль", self.current)
            account_field(card, "Новый пароль", self.new)
            note = account_text("После смены пароля все входы по паролю сервера завершатся. Личные учётные записи сохранят доступ.", "subtitle")
            note.setWordWrap(True)
            card.addWidget(note)
            actions = QHBoxLayout()
            actions.addStretch()
            change = QPushButton("Сменить пароль сервера")
            change.setObjectName("primary")
            change.clicked.connect(self.change_password)
            actions.addWidget(change)
            card.addSpacing(6)
            card.addLayout(actions)
        else:
            note = account_text("Изменить пароль может администратор, вошедший по паролю сервера.", "subtitle")
            note.setWordWrap(True)
            card.addWidget(note)
        self.content.addStretch(1)

    def change_password(self):
        payload = {"current_password": self.current.text(), "new_password": self.new.text()}
        def after(_):
            self.current.clear(); self.new.clear(); self.api.auth_failed = True
        self.run(lambda: self.api.request("PUT", "/auth/server-password", payload=payload), after)


class ProfileTab(AccountPanel):
    def __init__(self, api, parent=None):
        super().__init__(api, parent, scrollable=True)
        self.page_heading("Профиль", "Ваши данные для входа в рабочую карту.", "ЛИЧНЫЙ КАБИНЕТ")
        self.connection_note()
        card = self.surface()
        if api.identity.get("internal"):
            card.addWidget(account_text("Администратор", "section"))
            note = account_text("Вы вошли по паролю сервера. Для этого входа отдельный логин и личный пароль не используются.", "subtitle")
            note.setWordWrap(True)
            card.addWidget(note)
            if parent is not None and hasattr(parent, "tabs"):
                actions = QHBoxLayout()
                button = QPushButton("Открыть настройки сервера")
                button.clicked.connect(lambda: parent.tabs.setCurrentWidget(parent.server_tab))
                actions.addWidget(button)
                actions.addStretch()
                card.addLayout(actions)
        else:
            card.addWidget(account_text("Личные данные", "section"))
            self.login = QLineEdit(api.identity["login"])
            self.current, self.new = password_field(), password_field()
            self.current.setPlaceholderText("Для подтверждения изменений")
            self.new.setPlaceholderText("Оставьте пустым, чтобы сохранить пароль")
            account_field(card, "Логин", self.login)
            account_field(card, "Текущий пароль", self.current)
            account_field(card, "Новый пароль", self.new)
            note = account_text("Смена пароля завершит сеансы на других устройствах. На этом устройстве вход сохранится.", "subtitle")
            note.setWordWrap(True)
            card.addWidget(note)
            actions = QHBoxLayout()
            actions.addStretch()
            save = QPushButton("Сохранить изменения")
            save.setObjectName("primary")
            save.clicked.connect(self.save_profile)
            actions.addWidget(save)
            card.addSpacing(6)
            card.addLayout(actions)
        self.content.addStretch(1)

    def save_profile(self):
        payload = {"login": self.login.text(), "current_password": self.current.text()}
        if self.new.text(): payload["new_password"] = self.new.text()
        def after(user):
            self.api.identity = user; self.login.setText(user["login"]); self.current.clear(); self.new.clear()
            settings = load_settings(SETTINGS_PATH)
            if settings.get('server_url') == self.api.base_url and settings.get('server_token') == self.api.token:
                settings['user'] = user
                save_settings(SETTINGS_PATH, settings)
        self.run(lambda: self.api.request("PUT", "/auth/me", payload=payload), after)
