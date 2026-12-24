"""Editable file proposals. The server validates decisions again before committing."""
import copy
import math
from PyQt5.QtCore import pyqtSignal, Qt
from PyQt5.QtWidgets import (
    QCheckBox, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QWidget, QGroupBox, QFormLayout, QLineEdit, QComboBox,
    QSizePolicy,
)


def import_problem(plan):
    if not plan["rows"]:
        return "В файлах не найдены точки для импорта."
    for index, row in enumerate(plan["rows"]):
        action = row["action"]
        if action not in {"skip", "create", "update", "attach"}:
            return f"Точка {index + 1}: выберите действие."
        if action == "skip":
            continue
        if action in {"update", "attach"}:
            target_id = row.get("target") or ""
            if not target_id:
                return f"Точка {index + 1}: выберите, с какой точкой работать."
            if target_id.startswith("row:"):
                try:
                    target = int(target_id[4:])
                except ValueError:
                    return f"Точка {index + 1}: некорректная целевая точка."
                if target < 0 or target >= index or plan["rows"][target]["action"] == "skip":
                    return f"Точка {index + 1}: предыдущая точка пропущена."
                if target_id not in (row.get("previous") or []):
                    return f"Точка {index + 1}: повторно проверьте дубликаты."
            else:
                match_ids = {m.get("id") for m in (row.get("matches") or []) if isinstance(m, dict)}
                if target_id not in match_ids:
                    return f"Точка {index + 1}: выберите целевую точку из совпадений."
        if action != "attach":
            for field, limit in (("lat", 90), ("lng", 180)):
                number = row["point"].get(field)
                if not isinstance(number, (int, float)) or not math.isfinite(number) or abs(number) > limit:
                    return f"Точка {index + 1}: укажите числовые координаты WGS84."
    return ""


def _has_valid_coords(point):
    for field, limit in (("lat", 90), ("lng", 180)):
        number = (point or {}).get(field)
        if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number) or abs(number) > limit:
            return False
    return True


def accept_all_rows(plan):
    """Fill sensible defaults for every undecided import row without overwriting manual choices."""
    rows = (plan or {}).get("rows") or []
    resolved = 0
    for index, row in enumerate(rows):
        has_coords = _has_valid_coords(row.get("point"))
        matches = [m for m in (row.get("matches") or []) if isinstance(m, dict) and m.get("id")]
        match_id = matches[0]["id"] if matches else ""
        prev_id = ""
        for key in (row.get("previous") or []):
            if isinstance(key, str) and key.startswith("row:"):
                try:
                    t = int(key[4:])
                except ValueError:
                    continue
                if 0 <= t < index and rows[t].get("action") != "skip":
                    prev_id = key
                    break
        has_files = bool(row.get("files"))
        action = row.get("action") or ""
        if action not in {"skip", "create", "update", "attach"}:
            if match_id:
                if has_files:
                    row["action"], row["target"] = "attach", match_id
                elif has_coords:
                    row["action"], row["target"] = "update", match_id
                else:
                    row["action"], row["target"] = "skip", ""
            elif prev_id:
                if has_files:
                    row["action"], row["target"] = "attach", prev_id
                elif has_coords:
                    row["action"], row["target"] = "create", ""
                else:
                    row["action"], row["target"] = "skip", ""
            elif has_coords:
                row["action"], row["target"] = "create", ""
            else:
                row["action"], row["target"] = "skip", ""
            resolved += 1
        elif action in {"update", "attach"}:
            target_id = row.get("target") or ""
            valid_target = False
            if target_id.startswith("row:"):
                try:
                    t = int(target_id[4:])
                    valid_target = (
                        0 <= t < index
                        and rows[t].get("action") != "skip"
                        and target_id in (row.get("previous") or [])
                    )
                except ValueError:
                    valid_target = False
            elif target_id:
                valid_target = any(m["id"] == target_id for m in matches)
            if not valid_target:
                fallback = match_id or prev_id
                if fallback and (action == "attach" or has_coords):
                    row["target"] = fallback
                elif has_coords:
                    row["action"], row["target"] = "create", ""
                else:
                    row["action"], row["target"] = "skip", ""
                resolved += 1
        elif action == "create" and not has_coords:
            row["action"], row["target"] = "skip", ""
            resolved += 1
    return resolved


def import_summary(result):
    created = int(result.get("created", 0))
    updated = int(result.get("updated", 0))
    attached = int(result.get("attached", 0))
    updated_points = int(result.get("updated_points", updated + attached))
    skipped = int(result.get("skipped", 0))
    total = int(result.get("total", created + updated + attached + skipped))
    return (
        f"Отчёт по импорту (всего: {total}) — "
        f"Создано: {created}. "
        f"Обновлено: {updated_points} (данные: {updated}, прикреплено .car: {attached}). "
        f"Пропущено: {skipped}."
    )


class ImportReview(QFrame):
    changed = pyqtSignal()
    apply_requested = pyqtSignal()
    refresh_requested = pyqtSignal()
    cancel_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.plan = None
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.root.setSpacing(8)
        top_bar = QHBoxLayout()
        self.counts = QLabel()
        self.counts.setWordWrap(True)
        top_bar.addWidget(self.counts, 1)
        self.only_pending = QCheckBox("Только требующие выбора")
        self.only_pending.toggled.connect(self.apply_pending_filter)
        self.only_pending.hide()
        top_bar.addWidget(self.only_pending)
        self.accept_all = QPushButton("Согласиться со всеми")
        self.accept_all.clicked.connect(self.accept_all_pending)
        self.accept_all.hide()
        top_bar.addWidget(self.accept_all)
        self.root.addLayout(top_bar)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setMinimumHeight(80)
        self.root.addWidget(self.scroll, 1)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.root.addWidget(self.problem)
        buttons = QHBoxLayout()
        self.apply = QPushButton("Подтвердить импорт")
        self.apply.setObjectName("primary")
        self.apply.clicked.connect(self.apply_requested)
        buttons.addWidget(self.apply)
        refresh = QPushButton("Проверить дубликаты")
        refresh.clicked.connect(self.refresh_requested)
        buttons.addWidget(refresh)
        cancel = QPushButton("Отменить импорт")
        cancel.clicked.connect(self.cancel_requested)
        buttons.addWidget(cancel)
        self.root.addLayout(buttons)
        self.hide()

    def show_plan(self, plan):
        position = self.scroll.verticalScrollBar().value() if self.plan and self.plan.get("id") == plan.get("id") else 0
        self.plan = copy.deepcopy(plan)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSizeConstraint(QVBoxLayout.SetMinimumSize)
        self.fields, self.actions, self.targets, self.row_groups = [], [], [], []
        heading = QLabel("Проверьте данные точек и выберите действия. Укажите координаты в системе WGS84. После изменения названий повторите проверку дубликатов.")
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
            details = QWidget()
            details_layout = QVBoxLayout(details)
            details_layout.setContentsMargins(0, 0, 0, 0)
            details_layout.addWidget(source)
            notes = []
            if row["previous"]:
                notes.append("Похожие точки в этом импорте: " + ", ".join(str(int(key[4:]) + 1) for key in row["previous"]))
            for point in row["matches"]:
                notes.append(f"Возможный дубликат: {point.get('name') or point['id']}\n"
                             f"{point['lat']}, {point['lng']} · Глубина: {point.get('deep') or 'не указана'}\n"
                             f"Фильтры: {point.get('filters') or 'не указаны'} · Дебит: {point.get('debit') or 'не указан'}\n"
                             f"Комментарий: {point.get('comments') or 'нет'}\nВложения: {', '.join(point['fileNames']) or 'нет'}")
            label = QLabel("\n\n".join(notes))
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            details_layout.addWidget(label)
            details_button = QPushButton("Источник и совпадения ▾")
            details_button.setObjectName("quiet")
            details_button.setCheckable(True)
            details_button.toggled.connect(details.setVisible)
            form.addRow(details_button)
            form.addRow(details)
            details.hide()
            if row["issues"]:
                issues = QLabel("\n".join(row["issues"]))
                issues.setTextFormat(Qt.PlainText)
                issues.setWordWrap(True)
                form.addRow(issues)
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
            target.setCurrentIndex(max(0, target.findData(row["target"])))
            row["target"] = target.currentData()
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
            self.row_groups.append(group)
            action.currentIndexChanged.connect(lambda _, i=index: self.change_action(i))
            target.currentIndexChanged.connect(lambda _, i=index: self.change_target(i))
            layout.addWidget(group)
            self.change_action(index)
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self.scroll.setWidget(content)
        self.scroll.verticalScrollBar().setValue(position)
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

    def accept_all_pending(self):
        if not self.plan:
            return
        if not accept_all_rows(self.plan):
            return
        for index, row in enumerate(self.plan["rows"]):
            action_box = self.actions[index]
            target_box = self.targets[index]
            action_box.blockSignals(True)
            target_box.blockSignals(True)
            action_box.setCurrentIndex(max(0, action_box.findData(row.get("action") or "")))
            target_box.setCurrentIndex(max(0, target_box.findData(row.get("target") or "")))
            action_box.blockSignals(False)
            target_box.blockSignals(False)
            action = row.get("action") or ""
            target_box.setEnabled(action in {"attach", "update"})
            for edit in self.fields[index].values():
                edit.setEnabled(action not in {"skip", "attach"})
        self.validate()

    def _row_needs_attention(self, index, row):
        action = row.get("action") or ""
        if action not in {"skip", "create", "update", "attach"}:
            return True
        if action == "skip":
            return False
        if action in {"update", "attach"}:
            target_id = row.get("target") or ""
            if not target_id:
                return True
            if target_id.startswith("row:"):
                try:
                    t = int(target_id[4:])
                except ValueError:
                    return True
                rows = (self.plan or {}).get("rows") or []
                if t < 0 or t >= index or rows[t].get("action") == "skip" or target_id not in (row.get("previous") or []):
                    return True
            else:
                match_ids = {m.get("id") for m in (row.get("matches") or []) if isinstance(m, dict)}
                if target_id not in match_ids:
                    return True
        if action != "attach" and not _has_valid_coords(row.get("point")):
            return True
        return False

    def apply_pending_filter(self):
        rows = (self.plan or {}).get("rows") or []
        filter_on = self.only_pending.isChecked()
        for index, group in enumerate(getattr(self, "row_groups", [])):
            if index < len(rows):
                group.setVisible((not filter_on) or self._row_needs_attention(index, rows[index]))

    def validate(self):
        # During construction later row controls have not been created yet.
        rows = (self.plan or {}).get("rows") or []
        c_create = sum(1 for r in rows if r.get("action") == "create")
        c_attach = sum(1 for r in rows if r.get("action") == "attach")
        c_update = sum(1 for r in rows if r.get("action") == "update")
        c_skip = sum(1 for r in rows if r.get("action") == "skip")
        c_pending = len(rows) - (c_create + c_attach + c_update + c_skip)
        parts = [f"Всего: {len(rows)}", f"добавить: {c_create}", f"прикрепить .car: {c_attach}", f"обновить: {c_update}", f"пропустить: {c_skip}"]
        if c_pending:
            parts.append(f"нужен выбор: {c_pending}")
        self.counts.setText(" · ".join(parts))
        message = import_problem(self.plan)
        self.accept_all.setText(f"Согласиться со всеми ({c_pending})" if c_pending else "Согласиться со всеми")
        self.accept_all.setVisible(bool(message))
        self.only_pending.setVisible(bool(message) and len(rows) > 1)
        if not message and self.only_pending.isChecked():
            self.only_pending.blockSignals(True)
            self.only_pending.setChecked(False)
            self.only_pending.blockSignals(False)
        self.apply_pending_filter()
        self.problem.setText(message)
        self.problem.setVisible(bool(message))
        self.apply.setEnabled(not message)
        self.changed.emit()

    def clear(self):
        self.plan = None
        self.hide()
