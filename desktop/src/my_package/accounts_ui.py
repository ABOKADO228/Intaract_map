"""Login and server-owned account management. Password work runs outside the UI thread."""
from pathlib import Path
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout,
                            QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
                            QRadioButton, QVBoxLayout, QWidget)
from api_client import ApiClient, ApiUnavailable
from client_settings import normalize_server_url, save_settings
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
        self.setWindowTitle("Intaract Map Desktop — Вход")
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
        for text, name in [("INTARACT MAP", "brand"), ("Вход в приложение", "title"), ("Подключитесь к своей рабочей карте", "subtitle")]:
            label = QLabel(text)
            label.setObjectName(name)
            label.setWordWrap(True)
            content.addWidget(label)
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
        self.remember = QCheckBox("Запомнить сессию на этом устройстве")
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
            self.resume_button = QPushButton("Продолжить сохранённую сессию")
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


class AccountPanel(QWidget):
    session_ended = pyqtSignal()

    def run(self, action, after=None, on_error=None):
        if self.worker is not None:
            return
        self.setEnabled(False)
        self.worker = AccountTask(action, self)
        def result(value, error):
            self.status.setText(error or "Готово")
            if error and on_error:
                on_error(error)
            if not error and after:
                after(value)
        self.worker.result.connect(result)
        self.worker.finished.connect(self.task_finished)
        self.worker.start()

    def task_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.setEnabled(True)
        if self.api.auth_failed:
            self.session_ended.emit()


class UsersTab(AccountPanel):

    def __init__(self, api, parent=None):
        super().__init__(parent)
        self.api, self.worker = api, None
        layout = QVBoxLayout(self)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.refresh = QPushButton("Обновить пользователей")
        self.refresh.clicked.connect(self.load_users)
        layout.addWidget(self.refresh)
        form = QFormLayout()
        self.login = QLineEdit()
        self.password = password_field()
        self.role = QComboBox()
        self.role.addItem("Работник", "worker")
        self.role.addItem("Администратор", "admin")
        form.addRow("Логин нового пользователя", self.login)
        form.addRow("Пароль", self.password)
        form.addRow("Роль", self.role)
        layout.addLayout(form)
        create = QPushButton("Создать пользователя")
        create.clicked.connect(self.create_user)
        layout.addWidget(create)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.rows = QWidget()
        self.rows_layout = QVBoxLayout(self.rows)
        self.rows_layout.setAlignment(Qt.AlignTop)
        scroll.setWidget(self.rows)
        layout.addWidget(scroll, 1)
    def load_users(self):
        self.run(lambda: self.api.request("GET", "/auth/users"), self.show_users)

    def show_users(self, users):
        while self.rows_layout.count():
            self.rows_layout.takeAt(0).widget().deleteLater()
        for user in users:
            row = QWidget()
            line = QHBoxLayout(row)
            line.addWidget(QLabel(user["login"]), 1)
            role = QComboBox()
            role.addItem("Работник", "worker")
            role.addItem("Администратор", "admin")
            role.setCurrentIndex(1 if user["role"] == "admin" else 0)
            line.addWidget(role)
            role.activated.connect(lambda _, u=user, r=role: self.set_role(u["id"], r.currentData()))
            edit = QPushButton("Изменить")
            edit.clicked.connect(lambda _, u=user: self.edit_user(u))
            line.addWidget(edit)
            delete = QPushButton("Удалить")
            delete.clicked.connect(lambda _, u=user: self.delete_user(u))
            line.addWidget(delete)
            self.rows_layout.addWidget(row)

    def set_role(self, user_id, role):
        self.run(lambda: self.api.request("PUT", "/auth/users/" + user_id, payload={"role": role}))

    def create_user(self):
        payload = {"login": self.login.text(), "password": self.password.text(), "role": self.role.currentData()}
        def action():
            self.api.request("POST", "/auth/users", payload=payload)
            return self.api.request("GET", "/auth/users")
        def after(users):
            self.password.clear()
            self.login.clear()
            self.show_users(users)
        self.run(action, after)

    def delete_user(self, user):
        if QMessageBox.question(self, "Удалить пользователя", f"Удалить {user['login']} и завершить все его сессии?") != QMessageBox.Yes:
            return
        def action():
            self.api.request("DELETE", "/auth/users/" + user["id"])
            return self.api.request("GET", "/auth/users")
        self.run(action, self.show_users)

    def edit_user(self, user):
        dialog = QDialog(self)
        dialog.setWindowTitle("Изменить пользователя")
        dialog.resize(440, 290)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        login = QLineEdit(user["login"])
        password = password_field()
        password.setPlaceholderText("Оставьте пустым, чтобы сохранить пароль")
        role = QComboBox()
        role.addItem("Работник", "worker"); role.addItem("Администратор", "admin")
        role.setCurrentIndex(1 if user["role"] == "admin" else 0)
        form.addRow("Логин", login); form.addRow("Новый пароль", password); form.addRow("Роль", role)
        layout.addLayout(form)
        note = QLabel("Смена пароля завершит все сессии пользователя."); note.setWordWrap(True); layout.addWidget(note)
        status = QLabel(""); status.setWordWrap(True); layout.addWidget(status)
        save = QPushButton("Сохранить")
        def submit():
            payload = {"login": login.text(), "role": role.currentData()}
            if password.text(): payload["password"] = password.text()
            def action():
                self.api.request("PUT", "/auth/users/" + user["id"], payload=payload)
                self.api.identity = self.api.request("GET", "/auth/me")
                return self.api.request("GET", "/auth/users") if self.api.identity["role"] == "admin" else []
            def after(users):
                password.clear(); self.show_users(users); dialog.accept()
            self.run(action, after, status.setText)
        save.clicked.connect(submit); layout.addWidget(save)
        dialog.exec_()


class ServerSettingsTab(AccountPanel):
    def __init__(self, api, parent=None):
        # Reuse the account task lifecycle without the user-management form.
        QWidget.__init__(self, parent)
        self.api, self.worker = api, None
        layout = QVBoxLayout(self)
        title = QLabel("Настройки сервера"); title.setStyleSheet("font-size:24px; font-weight:600;"); layout.addWidget(title)
        layout.addWidget(QLabel(api.base_url))
        self.status = QLabel(""); self.status.setWordWrap(True); layout.addWidget(self.status)
        if api.identity.get("internal"):
            note = QLabel("Все входы по паролю сервера будут завершены. Личные учётные записи продолжат работать."); note.setWordWrap(True); layout.addWidget(note)
            self.current = password_field(); self.new = password_field()
            form = QFormLayout(); form.addRow("Текущий пароль сервера", self.current); form.addRow("Новый пароль сервера", self.new); layout.addLayout(form)
            change = QPushButton("Изменить пароль сервера"); change.clicked.connect(self.change_password); layout.addWidget(change)
        else:
            layout.addWidget(QLabel("Сменить пароль сервера может администратор, вошедший по паролю сервера."))
        layout.addStretch()

    def change_password(self):
        payload = {"current_password": self.current.text(), "new_password": self.new.text()}
        def after(_):
            self.current.clear(); self.new.clear(); self.api.auth_failed = True
        self.run(lambda: self.api.request("PUT", "/auth/server-password", payload=payload), after)


class ProfileTab(AccountPanel):
    def __init__(self, api, parent=None):
        QWidget.__init__(self, parent)
        self.api, self.worker = api, None
        layout = QVBoxLayout(self)
        title = QLabel("Профиль"); title.setStyleSheet("font-size:24px; font-weight:600;"); layout.addWidget(title)
        layout.addWidget(QLabel(api.base_url))
        self.status = QLabel(""); self.status.setWordWrap(True); layout.addWidget(self.status)
        if api.identity.get("internal"):
            layout.addWidget(QLabel("Администратор сервера"))
            note = QLabel("Пароль находится в «Админ-меню → Настройки сервера»."); layout.addWidget(note)
        else:
            self.login = QLineEdit(api.identity["login"]); self.current = password_field(); self.new = password_field()
            form = QFormLayout(); form.addRow("Логин", self.login); form.addRow("Текущий пароль", self.current); form.addRow("Новый пароль (необязательно)", self.new); layout.addLayout(form)
            note = QLabel("При смене пароля другие сессии завершатся. Текущий вход сохранится."); layout.addWidget(note)
            save = QPushButton("Сохранить профиль"); save.clicked.connect(self.save_profile); layout.addWidget(save)
        layout.addStretch()

    def save_profile(self):
        payload = {"login": self.login.text(), "current_password": self.current.text()}
        if self.new.text(): payload["new_password"] = self.new.text()
        def after(user):
            self.api.identity = user; self.current.clear(); self.new.clear()
        self.run(lambda: self.api.request("PUT", "/auth/me", payload=payload), after)
