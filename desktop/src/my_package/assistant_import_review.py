"""Editable file proposals. The server validates decisions again before committing."""
import copy
import math
from PyQt5.QtCore import pyqtSignal, Qt
from PyQt5.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QWidget, QGroupBox, QFormLayout, QLineEdit, QComboBox,
    QSizePolicy,
)


def import_problem(plan):
    for index, row in enumerate(plan["rows"]):
        action = row["action"]
        if action not in {"skip", "create", "update", "attach"}:
            return f"Точка {index + 1}: выберите действие."
        if action == "skip":
            continue
        if action in {"update", "attach"}:
            if not row["target"]:
                return f"Точка {index + 1}: выберите, с какой точкой работать."
            if row["target"].startswith("row:"):
                target = int(row["target"][4:])
                if target >= index or plan["rows"][target]["action"] == "skip":
                    return f"Точка {index + 1}: предыдущая точка пропущена."
        if action != "attach":
            for field, limit in (("lat", 90), ("lng", 180)):
                number = row["point"].get(field)
                if not isinstance(number, (int, float)) or not math.isfinite(number) or abs(number) > limit:
                    return f"Точка {index + 1}: укажите числовые координаты WGS84."
    return ""


def import_summary(result):
    return (f"Создано: {result['created']}. Обновлено: {result['updated']}. "
            f"Прикреплено к точкам: {result['attached']}. Пропущено: {result['skipped']}.")


class ImportReview(QFrame):
    apply_requested = pyqtSignal()
    refresh_requested = pyqtSignal()
    cancel_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.plan = None
        self.root = QVBoxLayout(self)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(230)
        self.root.addWidget(self.scroll)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.root.addWidget(self.problem)
        buttons = QHBoxLayout()
        self.apply = QPushButton("Подтвердить импорт")
        self.apply.setObjectName("primary")
        self.apply.clicked.connect(self.apply_requested)
        buttons.addWidget(self.apply)
        refresh = QPushButton("Проверить дубли")
        refresh.clicked.connect(self.refresh_requested)
        buttons.addWidget(refresh)
        cancel = QPushButton("Отменить импорт")
        cancel.clicked.connect(self.cancel_requested)
        buttons.addWidget(cancel)
        self.root.addLayout(buttons)
        self.hide()

    def show_plan(self, plan):
        self.plan = copy.deepcopy(plan)
        content = QWidget()
        layout = QVBoxLayout(content)
        self.fields, self.actions, self.targets = [], [], []
        heading = QLabel("Проверьте точки и выберите действия для дублей и замечаний. Координаты — WGS84. Для поиска существующей точки укажите её название и нажмите «Проверить дубли».")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        for warning in plan["warnings"]:
            label = QLabel(warning)
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            layout.addWidget(label)
        for index, row in enumerate(self.plan["rows"]):
            group = QGroupBox(f"Точка {index + 1}")
            form = QFormLayout(group)
            source = QLabel(row["source"])
            source.setTextFormat(Qt.PlainText)
            source.setWordWrap(True)
            form.addRow("Источник", source)
            notes = list(row["issues"])
            if row["previous"]:
                notes.append("Похожие точки внутри импорта: " + ", ".join(str(int(key[4:]) + 1) for key in row["previous"]))
            for point in row["matches"]:
                notes.append(f"Возможный дубль: {point.get('name') or point['id']}\n"
                             f"{point['lat']}, {point['lng']} · Глубина: {point.get('deep') or '—'}\n"
                             f"Фильтры: {point.get('filters') or '—'} · Дебит: {point.get('debit') or '—'}\n"
                             f"Комментарий: {point.get('comments') or '—'}\nВложения: {', '.join(point['fileNames']) or '—'}")
            label = QLabel("\n\n".join(notes))
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            form.addRow(label)
            action = QComboBox()
            action.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            action.setMinimumContentsLength(16)
            action.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            for title, value in (("Выберите действие…", ""), ("Пропустить", "skip"), ("Создать отдельную точку", "create")):
                action.addItem(title, value)
            if row["matches"] or row["previous"]:
                action.addItem("Обновить точку данными из файла", "update")
                action.addItem("Только прикрепить файлы к точке", "attach")
            action.setCurrentIndex(max(0, action.findData(row["action"])))
            form.addRow("Действие", action)
            target = QComboBox()
            target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            target.setMinimumContentsLength(16)
            target.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            target.addItem("Выберите точку…", "")
            for p in row["matches"]:
                target.addItem(f"{p.get('name') or p['id']} · {p['lat']}, {p['lng']}", p["id"])
            for key in row["previous"]:
                target.addItem(f"Точка {int(key[4:]) + 1} из этого импорта", key)
            form.addRow("К какой точке", target)
            fields = {}
            for field, title in (("name", "Название"), ("lat", "Широта"), ("lng", "Долгота"), ("deep", "Глубина"), ("filters", "Фильтры"), ("debit", "Дебит"), ("comments", "Комментарий")):
                value = row["point"].get(field)
                edit = QLineEdit("" if value is None else str(value))
                edit.setAccessibleName(f"Точка {index + 1}: {title}")
                edit.textChanged.connect(lambda text, i=index, key=field: self.edit_field(i, key, text))
                fields[field] = edit
                form.addRow(title, edit)
            files = QLabel("Вложения: " + (", ".join(plan["files"][key]["name"] for key in row["files"]) or "нет"))
            files.setTextFormat(Qt.PlainText)
            files.setWordWrap(True)
            form.addRow(files)
            self.fields.append(fields)
            self.actions.append(action)
            self.targets.append(target)
            action.currentIndexChanged.connect(lambda _, i=index: self.change_action(i))
            target.currentIndexChanged.connect(lambda _, i=index: self.change_target(i))
            layout.addWidget(group)
            self.change_action(index)
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self.scroll.setWidget(content)
        self.validate()
        self.show()

    def edit_field(self, index, field, text):
        value = text
        if field in {"lat", "lng"}:
            try:
                value = float(text.replace(",", "."))
            except ValueError:
                value = None
        self.plan["rows"][index]["point"][field] = value
        self.validate()

    def change_action(self, index):
        action = self.actions[index].currentData()
        self.plan["rows"][index]["action"] = action
        self.targets[index].setEnabled(action in {"attach", "update"})
        for edit in self.fields[index].values():
            edit.setEnabled(action not in {"skip", "attach"})
        self.validate()

    def change_target(self, index):
        self.plan["rows"][index]["target"] = self.targets[index].currentData()
        self.validate()

    def validate(self):
        # During construction later row controls have not been created yet.
        message = import_problem(self.plan)
        self.problem.setText(message)
        self.apply.setEnabled(not message)

    def clear(self):
        self.plan = None
        self.hide()
