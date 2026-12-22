"""Login and server-owned account management. Password work runs outside the UI thread."""
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout,
                            QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
                            QVBoxLayout, QWidget)
from api_client import ApiClient, ApiUnavailable
from client_settings import normalize_server_url, save_settings
from config import SETTINGS_PATH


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
        self.resize(500, 370)
        self.setStyleSheet("QDialog {background:white; color:#365445; font:13px 'Segoe UI';} QLineEdit, QComboBox {padding:8px; border:1px solid #dce7dc; border-radius:6px;} QPushButton {padding:10px; background:#247663; color:white; border:0; border-radius:7px;}")
        layout = QVBoxLayout(self)
        title = QLabel("Вход в Intaract Map")
        title.setStyleSheet("font-size:22px; font-weight:600; padding:12px")
        layout.addWidget(title)
        form = QFormLayout()
        self.url = QLineEdit(settings["server_url"])
        self.mode = QComboBox()
        self.mode.addItem("Сотрудник", "user")
        self.mode.addItem("Встроенный администратор (internal)", "internal")
        self.login = QLineEdit()
        self.login_label = QLabel("Логин")
        self.password = password_field()
        self.password_label = QLabel("Пароль пользователя")
        form.addRow("Адрес сервера", self.url)
        form.addRow("Войти как", self.mode)
        form.addRow(self.login_label, self.login)
        form.addRow(self.password_label, self.password)
        layout.addLayout(form)
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.remember = QCheckBox("Запомнить сессию на этом устройстве")
        self.remember.setChecked(settings.get("remember_keys", False))
        layout.addWidget(self.remember)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.button = QPushButton("Войти")
        self.button.clicked.connect(self.sign_in)
        self.password.returnPressed.connect(self.sign_in)
        layout.addWidget(self.button)
        if settings.get("server_token", "").startswith("session."):
            resume = QPushButton("Продолжить сохранённую сессию")
            resume.clicked.connect(self.resume_session)
            layout.addWidget(resume)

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
        self.worker.start()

    def change_mode(self):
        internal = self.mode.currentData() == "internal"
        self.login.setEnabled(not internal)
        self.login.setVisible(not internal)
        self.login_label.setVisible(not internal)
        self.password.clear()
        self.password_label.setText("Пароль сервера" if internal else "Пароль пользователя")

    def sign_in(self):
        if self.worker is not None:
            return
        try:
            url = normalize_server_url(self.url.text())
            if not self.password.text() or (self.mode.currentData() == "user" and not self.login.text().strip()):
                raise ValueError("Заполните учётные данные.")
        except ValueError as error:
            self.status.setText(str(error))
            return
        api = ApiClient(url, token="login")
        mode, login, password = self.mode.currentData(), self.login.text(), self.password.text()
        self.button.setEnabled(False)
        self.status.setText("Входим…")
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
        self.button.setEnabled(True)
        if self.api is not None:
            self.password.clear()
            self.accept()

    def reject(self):
        if self.worker is None:
            super().reject()


class UsersTab(QWidget):
    session_ended = pyqtSignal()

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
        if api.identity.get("internal"):
            layout.addWidget(QLabel("Пароль сервера · только internal"))
            self.current = password_field()
            self.new = password_field()
            self.current.setPlaceholderText("Текущий пароль сервера")
            self.new.setPlaceholderText("Новый пароль сервера")
            layout.addWidget(self.current)
            layout.addWidget(self.new)
            change = QPushButton("Изменить пароль сервера и завершить сессии internal")
            change.clicked.connect(self.change_password)
            layout.addWidget(change)

    def run(self, action, after=None):
        if self.worker is not None:
            return
        self.setEnabled(False)
        self.worker = AccountTask(action, self)
        def result(value, error):
            self.status.setText(error or "Готово")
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

    def change_password(self):
        payload = {"current_password": self.current.text(), "new_password": self.new.text()}
        def after(_):
            self.current.clear()
            self.new.clear()
            self.api.auth_failed = True
        self.run(lambda: self.api.request("PUT", "/auth/server-password", payload=payload), after)
