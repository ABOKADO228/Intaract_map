"""Flat workspace menus constrained to the application and its current screen."""
from PyQt5.QtCore import QByteArray, QEvent, QPoint, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import (QAction, QApplication, QFrame, QLabel, QPushButton,
                            QScrollArea, QStyle, QStyleOptionButton, QStylePainter,
                            QVBoxLayout, QWidget)


_ICONS = {
    "Карта": '<path d="m3 5 6-2 6 2 6-2v16l-6 2-6-2-6 2V5Z M9 3v16 M15 5v16"/>',
    "Профиль": '<circle cx="12" cy="8" r="3.5"/><path d="M5 21v-2a7 7 0 0 1 14 0v2"/>',
    "Точки на карте": '<path d="M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 0 1 14 0Z"/><circle cx="12" cy="10" r="2"/>',
    "Карты и синхронизация": '<path d="M20 7a9 9 0 0 0-15-2L3 7 M3 3v4h4 M4 17a9 9 0 0 0 15 2l2-2 M17 17h4v4"/>',
    "Пользователи": '<circle cx="9" cy="8" r="3"/><path d="M3 21v-2a6 6 0 0 1 12 0v2 M16 5a3 3 0 0 1 0 6 M21 21v-2a6 6 0 0 0-4-5"/>',
    "Настройки сервера": '<path d="M4 6h16 M4 12h16 M4 18h16"/><path fill="white" d="M8 3h4v6H8z M15 9h4v6h-4z M6 15h4v6H6z"/>',
    "logout": '<path d="M10 3H4v18h6 M10 12h11 M17 8l4 4-4 4"/>',
    "import": '<path d="M12 3v12 M8 11l4 4 4-4 M4 16v5h16v-5"/>',
    "export": '<path d="M12 16V4 M8 8l4-4 4 4 M4 16v5h16v-5"/>',
    "edit": '<path d="m4 16 12-12 4 4L8 20H4v-4Z M13 7l4 4"/>',
    "delete": '<path d="M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7"/>',
}


def action_icon(text):
    key = text
    for prefix, icon in [("Выйти", "logout"), ("Сменить подключение", "logout"),
                         ("Импорт", "import"), ("Экспорт", "export"),
                         ("Изменить", "edit"), ("Удалить", "delete")]:
        if text.startswith(prefix):
            key = icon
            break
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
           'fill="none" stroke="#6e8b7c" stroke-width="1.6" stroke-linecap="round" '
           'stroke-linejoin="round">' + _ICONS.get(key, _ICONS["Карта"]) + '</svg>')
    pixmap = QPixmap(40, 40)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


class MenuButton(QPushButton):
    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, max(0, self.width() - 34))
        painter = QStylePainter(self)
        painter.drawControl(QStyle.CE_PushButton, option)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#718579"), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y = self.width() - 16, self.height() // 2
        direction = -1 if self.property("expanded") else 1
        painter.drawLine(x - 3, y - direction, x, y + 2 * direction)
        painter.drawLine(x, y + 2 * direction, x + 3, y - direction)


class NavigationItemButton(QPushButton):
    def __init__(self, text):
        super().__init__(text)
        self.setProperty("intaractOwnFocus", True)
        self.keyboard_focus = False

    def focusInEvent(self, event):
        self.keyboard_focus = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.keyboard_focus = False
        super().focusOutEvent(event)

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        # Windows paints a dotted rectangle inside the label unless the native
        # focus state is cleared. Keyboard focus has its own small indicator.
        option.state &= ~(QStyle.State_HasFocus | QStyle.State_KeyboardFocusChange)
        painter = QStylePainter(self)
        painter.drawControl(QStyle.CE_PushButton, option)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        if self.property("active"):
            painter.setBrush(QColor("#4d937b"))
            painter.drawRoundedRect(2, (self.height() - 16) // 2, 2, 16, 1, 1)
        if self.hasFocus() and self.keyboard_focus:
            painter.setBrush(QColor("#83a795"))
            painter.drawEllipse(self.width() - 14, (self.height() - 4) // 2, 4, 4)


class NavigationSection(QFrame):
    def __init__(self, popup, title):
        super().__init__(popup.content)
        self.popup = popup
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 9, 0, 2)
        self.body.setSpacing(2)
        label = QLabel(title.upper())
        label.setObjectName("navigationSection")
        self.body.addWidget(label)

    def addAction(self, text, callback):
        return self.popup.add_item(self, self.body, text, callback)


class NavigationPopup(QFrame):
    def __init__(self, owner, trigger, title):
        super().__init__(owner, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.owner, self.trigger = owner, trigger
        self.items = []
        self.setObjectName("navigationPopup")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoMouseReplay)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setStyleSheet("""
            QFrame#navigationPopup { background: white; border: 1px solid #dfe8e1; border-radius: 12px; }
            QWidget#navigationContent { background: transparent; }
            QScrollArea { background: transparent; border: 0; }
            QLabel#navigationSection { color: #8a9b90; font: 600 10px 'Segoe UI'; letter-spacing: 1.2px; padding: 7px 12px 5px; }
            QFrame#navigationDivider { background: #e8eee9; border: 0; min-height: 1px; max-height: 1px; margin: 5px 10px; }
            QPushButton { text-align: left; background: transparent; color: #365747; border: 1px solid transparent; border-radius: 7px; padding: 9px 12px; font: 13px 'Segoe UI'; }
            QPushButton:hover { background: #f3f6f4; }
            QPushButton:focus { border-color: transparent; }
            QPushButton[active="true"] { color: #24705a; }
            QPushButton[danger="true"] { color: #a45b50; }
            QPushButton:disabled { color: #a1aea5; }
            QScrollBar:vertical { width: 6px; background: transparent; }
            QScrollBar::handle:vertical { background: #d3dfd5; border-radius: 3px; min-height: 24px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(7, 7, 7, 7)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.content = QWidget()
        self.content.setObjectName("navigationContent")
        self.body = QVBoxLayout(self.content)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(2)
        label = QLabel(title.upper())
        label.setObjectName("navigationSection")
        self.body.addWidget(label)
        self.scroll.setWidget(self.content)
        root.addWidget(self.scroll)
        trigger.clicked.connect(self.toggle)
        owner.installEventFilter(self)

    def add_item(self, group, layout, text, callback):
        action = QAction(text, group)
        QFrame.addAction(group, action)
        action.triggered.connect(callback)
        button = NavigationItemButton(text)
        button.setIcon(action_icon(text))
        button.setMinimumHeight(40)
        button.setCursor(Qt.PointingHandCursor)
        button.setProperty("danger", text.startswith(("Выйти", "Удалить")))
        button.installEventFilter(self)
        def invoke():
            self.hide()
            action.trigger()
        button.clicked.connect(invoke)
        action.changed.connect(lambda: (button.setEnabled(action.isEnabled()), button.setVisible(action.isVisible())))
        layout.addWidget(button)
        self.items.append((action, button))
        return action

    def addAction(self, text, callback):
        return self.add_item(self, self.body, text, callback)

    def addSection(self, title):
        section = NavigationSection(self, title)
        self.body.addWidget(section)
        return section

    def addSeparator(self):
        divider = QFrame()
        divider.setObjectName("navigationDivider")
        self.body.addWidget(divider)

    def set_active(self, text):
        for action, button in self.items:
            button.setProperty("active", action.text() == text)
            button.style().unpolish(button)
            button.style().polish(button)

    def available_bounds(self):
        bounds = self.owner.rect().translated(self.owner.mapToGlobal(QPoint(0, 0)))
        screen = QApplication.screenAt(self.trigger.mapToGlobal(self.trigger.rect().center()))
        if screen is not None:
            bounds = bounds.intersected(screen.availableGeometry())
        return bounds.adjusted(12, 12, -12, -12)

    def place(self):
        for widget in self.findChildren(QWidget):
            widget.ensurePolished()
        self.body.activate()
        bounds = self.available_bounds()
        width = min(300, bounds.width())
        height = min(max(self.content.sizeHint().height(), self.content.minimumSizeHint().height()) + 18, bounds.height())
        anchor = self.trigger.rect().translated(self.trigger.mapToGlobal(QPoint(0, 0)))
        x = max(bounds.left(), min(anchor.right() - width + 1, bounds.right() - width + 1))
        y = anchor.bottom() + 8
        if y + height > bounds.bottom() + 1:
            y = anchor.top() - height - 8
        y = max(bounds.top(), min(y, bounds.bottom() - height + 1))
        self.setGeometry(x, y, width, height)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#dfe8e1"), 1))
        painter.setBrush(QColor("white"))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 12, 12)

    def toggle(self):
        if self.isVisible():
            self.hide()
            return
        for popup in self.owner.findChildren(NavigationPopup):
            if popup is not self:
                popup.hide()
        self.place()
        self.show()
        self.place()
        buttons = self.visible_buttons()
        if buttons:
            next((button for button in buttons if button.property("active")), buttons[0]).setFocus(Qt.PopupFocusReason)

    def visible_buttons(self):
        return [button for _, button in self.items if button.isVisibleTo(self.content) and button.isEnabled()]

    def showEvent(self, event):
        self.trigger.setProperty("expanded", True)
        self.trigger.update()
        super().showEvent(event)

    def hideEvent(self, event):
        self.trigger.setProperty("expanded", False)
        self.trigger.update()
        super().hideEvent(event)

    def handle_key(self, event):
        if event.key() == Qt.Key_Escape:
            self.hide()
            self.trigger.setFocus()
            return True
        if event.key() in (Qt.Key_Down, Qt.Key_Up, Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Home, Qt.Key_End):
            buttons = self.visible_buttons()
            if buttons:
                focused = QApplication.focusWidget()
                index = buttons.index(focused) if focused in buttons else -1
                if event.key() == Qt.Key_Home:
                    index = 0
                elif event.key() == Qt.Key_End:
                    index = len(buttons) - 1
                else:
                    index = (index + (-1 if event.key() in (Qt.Key_Up, Qt.Key_Backtab) else 1)) % len(buttons)
                buttons[index].keyboard_focus = True
                buttons[index].setFocus(Qt.TabFocusReason)
                buttons[index].update()
                self.scroll.ensureWidgetVisible(buttons[index])
            return True
        return False

    def keyPressEvent(self, event):
        if not self.handle_key(event):
            super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        if watched is self.owner and event.type() in (QEvent.Move, QEvent.Resize, QEvent.Hide):
            self.hide()
        if event.type() == QEvent.KeyPress and self.isVisible() and self.handle_key(event):
            return True
        return super().eventFilter(watched, event)
