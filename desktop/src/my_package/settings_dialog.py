"""Server connection settings, also usable when the server is unreachable."""
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QScrollArea
from api_client import ApiClient, ApiError
from client_settings import normalize_server_url, save_settings
from config import SETTINGS_PATH


class ConnectionCheck(QThread):
    result = pyqtSignal(str)

    def __init__(self, url, token, parent):
        super().__init__(parent)
        self.api = ApiClient(url, token=token)

    def run(self):
        try:
            self.api.request("GET", "/health", timeout=(4, 8), allow_redirects=False)
            self.result.emit("Соединение с сервером установлено. Сохраните настройки.")
        except ApiError as error:
            self.result.emit(str(error))


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None, *, path=SETTINGS_PATH):
        super().__init__(parent)
        self.path = path
        self.settings = dict(settings)
        self.worker = None
        self.setWindowTitle("Настройки карты")
        self.resize(580, 530)
        self.setStyleSheet("QDialog {background: white; color:#365445; font:13px 'Segoe UI';} QLineEdit {padding:9px; border:1px solid #dce7dc; border-radius:7px;} QPushButton {padding:10px 16px; border:1px solid #dce7dc; border-radius:8px; background:#f2f7f1; color:#37664c;} QLabel {color:#607b65;}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        title = QLabel("Настройки карты")
        title.setStyleSheet("font-size:23px; font-weight:600; color:#2b5741;")
        layout.addWidget(title)
        form = QFormLayout()
        self.server_url = QLineEdit(settings["server_url"])
        self.server_url.setPlaceholderText("https://map.example.ru")
        self.server_token = QLineEdit(settings.get("server_token", ""))
        self.server_token.setEchoMode(QLineEdit.Password)
        form.addRow("Адрес сервера", self.server_url)
        self.server_token.setPlaceholderText("Введите пароль сервера")
        form.addRow("Пароль сервера", self.server_token)
        layout.addLayout(form)
        self.remember = QCheckBox("Запомнить пароль сервера")
        self.remember.setChecked(settings.get("remember_keys", False))
        layout.addWidget(self.remember)
        privacy = QLabel("Адрес сервера сохраняется автоматически. Если включить «Запомнить пароль сервера», пароль будет сохранён на устройстве без шифрования. API-ключ ИИ указывается в настройках помощника.")
        privacy.setWordWrap(True)
        layout.addWidget(privacy)
        self.check_button = QPushButton("Проверить сервер")
        self.check_button.clicked.connect(self.check_connection)
        layout.addWidget(self.check_button)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        help_text = QLabel("<b>Как подключиться</b><br>1. Получите адрес сервера и пароль у администратора.<br>2. Введите их в поля выше и нажмите «Проверить сервер».<br>3. Сохраните настройки и перезапустите приложение.<br><br><b>Как обновить пароль</b><br>Получите новый пароль у администратора, замените его здесь, сохраните настройки и перезапустите приложение.<br><br>Если подключение не установлено, проверьте адрес и пароль. Если ошибка повторяется, обратитесь к администратору.")
        help_text.setOpenExternalLinks(True)
        help_text.setWordWrap(True)
        help_text.setMinimumHeight(help_text.heightForWidth(530))
        instructions = QScrollArea()
        instructions.setWidgetResizable(True)
        instructions.setFrameShape(0)
        instructions.setWidget(help_text)
        instructions.setMinimumHeight(180)
        layout.addWidget(instructions, 1)
        controls = QHBoxLayout()
        self.cancel_button = QPushButton("Отмена")
        self.cancel_button.clicked.connect(self.reject)
        self.save_button = QPushButton("Сохранить")
        self.save_button.setStyleSheet("background:#247663; color:white;")
        self.save_button.clicked.connect(self.save)
        controls.addWidget(self.cancel_button)
        controls.addWidget(self.save_button)
        layout.addLayout(controls)

    def check_connection(self):
        try:
            url = normalize_server_url(self.server_url.text())
            if not self.server_token.text().strip():
                raise ValueError("Введите пароль сервера.")
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.check_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        for field in (self.server_url, self.server_token, self.remember):
            field.setEnabled(False)
        self.status.setText("Проверяем подключение…")
        self.worker = ConnectionCheck(url, self.server_token.text().strip(), self)
        self.worker.result.connect(self.status.setText)
        self.worker.finished.connect(self.check_finished)
        self.worker.start()

    def check_finished(self):
        self.worker.deleteLater()
        self.worker = None
        for button in (self.check_button, self.save_button, self.cancel_button):
            button.setEnabled(True)
        for field in (self.server_url, self.server_token, self.remember):
            field.setEnabled(True)

    def save(self):
        try:
            if not self.server_token.text().strip():
                raise ValueError("Введите пароль сервера.")
            settings = {"server_url": normalize_server_url(self.server_url.text()), "server_token": self.server_token.text().strip(),
                        "carto_key": self.settings.get("carto_key", ""), "remember_keys": self.remember.isChecked()}
            save_settings(self.path, settings)
        except ValueError as error:
            self.status.setText(str(error))
            return
        except OSError:
            self.status.setText("Не удалось сохранить. Проверьте адрес сервера и доступность папки данных.")
            return
        self.settings = settings
        self.accept()

    def reject(self):
        if self.worker is None:
            super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
        else:
            super().closeEvent(event)
