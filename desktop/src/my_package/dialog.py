import base64
import binascii
import json
from html_json import script_json
from local_web_page import harden_view
import os
import uuid
import hashlib
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QObject, Qt, pyqtSignal, pyqtSlot, QUrl
from PyQt5.QtWebChannel import QWebChannel
from PyQt5.QtWebEngineWidgets import QWebEngineView
from PyQt5.QtWidgets import QMainWindow, QMessageBox, QSizePolicy, QVBoxLayout, QWidget

from config import FILE_DIR, RESOURCES_DIR
from local_drafts import read_draft, write_draft


class DialogBridge(QObject):
    formDataSubmitted = pyqtSignal(dict)
    cancelRequested = pyqtSignal()

    @pyqtSlot(str)
    def saveDraft(self, value):
        self.parent().save_draft(json.loads(value))

    @pyqtSlot()
    def cancel(self):
        self.cancelRequested.emit()

    @pyqtSlot(str)
    def sendFormData(self, json_data):
        try:
            data = json.loads(json_data)
            files_data = data.get("files", [])
            saved_file_names = []

            data.setdefault("existingFileNames", [])

            for file_item in files_data:
                file_data = file_item.get("fileData")
                file_name = file_item.get("fileName")
                if not file_data:
                    continue

                try:
                    if file_data == "data:":
                        base64_data = b""
                    else:
                        base64_data = file_data.split(",", 1)[1] if file_data.startswith("data:") else file_data
                    file_bytes = base64.b64decode(base64_data)

                    base_name, extension = os.path.splitext(file_name)
                    unique_name = f"{base_name}_{uuid.uuid4().hex[:8]}{extension}"
                    owner = self.parent().parent() if self.parent() is not None else None
                    directory = owner.data_manager.file_dir if owner is not None else FILE_DIR
                    file_path = Path(directory) / unique_name
                    file_path.parent.mkdir(parents=True, exist_ok=True)
                    with open(file_path, "wb") as handle:
                        handle.write(file_bytes)

                    saved_file_names.append(unique_name)
                except (binascii.Error, Exception) as exc:
                    print(f"Ошибка обработки файла '{file_name}': {exc}")

            data["fileNames"] = saved_file_names
            self.formDataSubmitted.emit(data)

        except json.JSONDecodeError as exc:
            print(f"Ошибка parsing JSON: {exc}")


class DialogWindow(QMainWindow):
    dataSubmitted = pyqtSignal(dict)
    closed = pyqtSignal()

    def __init__(self, parent=None, initial_data: Optional[dict] = None, coordinates=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowFlags(Qt.Dialog | Qt.WindowTitleHint | Qt.WindowSystemMenuHint | Qt.WindowCloseButtonHint)
        self.setWindowTitle("Изменить точку" if initial_data is not None else "Добавить точку")
        self.setMinimumSize(480, 520)
        available = self.screen().availableGeometry()
        self.resize(min(620, available.width() - 64), min(760, available.height() - 64))
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.initial_data = initial_data
        self.draft_confirmed = False
        key = str((initial_data or {}).get('id') or 'new')
        directory = parent.data_manager.data_path if parent is not None else Path(FILE_DIR).parent
        self.draft_path = Path(directory) / 'point_drafts' / (hashlib.sha256(key.encode()).hexdigest() + '.json')
        self.draft_error = ''
        try:
            self.form_draft = read_draft(self.draft_path)
        except (ValueError, OSError):
            self.form_draft = None
            self.draft_error = 'Не удалось прочитать черновик. Исходный файл сохранён.'
        point = initial_data or {}
        self.coordinates = coordinates if coordinates is not None else (point.get("lat"), point.get("lng"))

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.form = QWebEngineView()
        harden_view(self.form)
        self.form.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        layout.addWidget(self.form, 1)
        self.setup_web_channel()
        self.load_template()

    def closeEvent(self, event):
        super().closeEvent(event)
        if event.isAccepted():
            self.closed.emit()

    def save_draft(self, value):
        if self.draft_confirmed:
            return
        try:
            write_draft(self.draft_path, value)
        except (OSError, ValueError, TypeError) as error:
            self.draft_error = str(error)
            QMessageBox.warning(self, 'Черновик', 'Не удалось сохранить черновик: ' + str(error))

    def clear_draft(self):
        self.draft_path.unlink(missing_ok=True)
        self.draft_confirmed = True

    def load_template(self):
        html_template = self.read_file("form_template.html")

        if not html_template:
            QMessageBox.critical(self, "Ошибка", "Не удалось загрузить шаблон ввода")
            return

        initial_json = (
            script_json(self.initial_data)
        )
        html_with_data = html_template.replace(
            "<!-- {{INITIAL_DATA}} -->",
            f"<script>window.initialFormData = {initial_json}; window.formCoordinates = {script_json(self.coordinates)}; window.initialPointDraft = {script_json(self.form_draft)}; window.initialDraftError = {script_json(self.draft_error)};</script>",
        )

        self.form.setHtml(
            html_with_data, QUrl.fromLocalFile(str(Path(RESOURCES_DIR).resolve()) + "/")
        )

    def read_file(self, filename):
        try:
            file_path = Path(RESOURCES_DIR) / filename
            with open(file_path, "r", encoding="utf-8") as handle:
                return handle.read()
        except Exception as exc:
            print(f"Ошибка чтения файла {filename}: {exc}")
            return None

    def setup_web_channel(self):
        self.bridge = DialogBridge(self)
        self.bridge.formDataSubmitted.connect(self.dataSubmitted)
        self.bridge.cancelRequested.connect(self.close)
        self.channel = QWebChannel()
        self.channel.registerObject("dialogBridge", self.bridge)
        self.form.page().setWebChannel(self.channel)
