"""Shared choice lists and keyboard focus for desktop controls."""
from pathlib import Path
import atexit
import sys
from PyQt5.QtCore import QEvent, QObject, QPoint, QSize, QTimer, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen
from PyQt5 import sip
from PyQt5.QtWidgets import (QAbstractButton, QApplication, QComboBox, QFocusFrame,
                            QListView, QProxyStyle, QStyle, QStyleFactory,
                            QStyledItemDelegate, QToolTip, QWidget)
from config import RESOURCES_DIR


class ChoiceDelegate(QStyledItemDelegate):
    def __init__(self, combo):
        super().__init__(combo)
        self.combo = combo

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width() + 42, max(38, size.height() + 16))

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(option.font)
        if option.state & (QStyle.State_Selected | QStyle.State_MouseOver):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#eff5f1"))
            painter.drawRoundedRect(option.rect.adjusted(4, 2, -4, -2), 7, 7)
        enabled = bool(index.flags() & Qt.ItemIsEnabled)
        painter.setPen(QColor("#365747" if enabled else "#9ba99f"))
        text_rect = option.rect.adjusted(14, 0, -36, 0)
        text = str(index.data(Qt.DisplayRole) or "")
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft,
                         option.fontMetrics.elidedText(text, Qt.ElideRight, max(0, text_rect.width())))
        if index.row() == self.combo.currentIndex():
            x, y = option.rect.right() - 19, option.rect.center().y()
            painter.setPen(QPen(QColor("#4d937b"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawLine(x - 4, y, x - 1, y + 3)
            painter.drawLine(x - 1, y + 3, x + 5, y - 3)
        painter.restore()

    def helpEvent(self, event, view, option, index):
        if event.type() == QEvent.ToolTip:
            QToolTip.showText(event.globalPos(), str(index.data(Qt.DisplayRole) or ""), view)
            return True
        return super().helpEvent(event, view, option, index)


def style_choice(combo):
    if combo.property("intaractChoice"):
        return
    combo.setProperty("intaractChoice", True)
    # Render choices consistently across platform themes, retaining soft focus.
    app = QApplication.instance()
    style = getattr(app, "_intaract_choice_style", None)
    if style is None:
        style = SoftFocusStyle(QStyleFactory.create("Fusion"))
        style.setParent(app)
        app._intaract_choice_style = style
    combo.setStyle(style)
    view = QListView()
    view.setMouseTracking(True)
    view.setUniformItemSizes(True)
    view.setSpacing(1)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    view.setStyleSheet("""
        QListView { background: white; color: #365747; border: 0; padding: 5px 0; outline: 0; }
        QScrollBar:vertical { width: 6px; background: white; }
        QScrollBar::handle:vertical { background: #d3dfd5; border-radius: 3px; min-height: 24px; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
    """)
    combo.setView(view)
    combo.setItemDelegate(ChoiceDelegate(combo))
    combo.setMaxVisibleItems(8)
    arrow = (Path(RESOURCES_DIR) / "assets/chevron-down.svg").as_posix()
    combo.setStyleSheet(combo.styleSheet() + """
        QComboBox { padding-right: 32px; }
        QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; border: 0; width: 30px; }
        QComboBox::down-arrow { width: 14px; height: 14px; image: url(""" + '"' + arrow + '"' + """); }
    """)
    container = view.window()
    container.setObjectName("intaractChoicePopup")
    container.setProperty("intaractChoiceOwner", combo)
    combo._intaract_choice_popup = container
    container.setStyleSheet("QFrame#intaractChoicePopup {background:white; border:1px solid #dfe8e1; border-radius:9px;}")


def place_choice_popup(container):
    try:
        if not container.isVisible():
            return
        combo = container.property("intaractChoiceOwner")
        owner = combo.window()
        row_height = max(1, combo.view().sizeHintForRow(0))
        desired_height = min(container.height(), (row_height + 2 * combo.view().spacing()) * 8 + 32)
        if desired_height > owner.height() - 20 and owner.parentWidget() is not None:
            owner = owner.parentWidget().window()
        bounds = owner.rect().translated(owner.mapToGlobal(QPoint(0, 0)))
        screen = QApplication.screenAt(combo.mapToGlobal(combo.rect().center()))
        if screen is not None:
            bounds = bounds.intersected(screen.availableGeometry())
        bounds = bounds.adjusted(10, 10, -10, -10)
        if (bounds.width() < 100 or bounds.height() < 80) and owner.parentWidget() is None and screen is not None:
            bounds = screen.availableGeometry().adjusted(10, 10, -10, -10)
        anchor = combo.rect().translated(combo.mapToGlobal(QPoint(0, 0)))
        width = min(max(220, combo.width(), container.width()), bounds.width())
        height = min(desired_height, bounds.height())
        x = max(bounds.left(), min(anchor.left(), bounds.right() - width + 1))
        y = anchor.bottom() + 6
        if y + height > bounds.bottom() + 1:
            y = anchor.top() - height - 6
        y = max(bounds.top(), min(y, bounds.bottom() - height + 1))
        container.setGeometry(x, y, width, height)
        combo.view().setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    except RuntimeError:
        # A dialog can be destroyed before its queued Show callback runs.
        return


class KeyboardFocusFrame(QFocusFrame):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#98b7a5"), 1, Qt.SolidLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -2, -2), 9, 9)


class ChoiceStyler(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.focus_frame = None

    def hide_focus_frame(self):
        if self.focus_frame is not None and not sip.isdeleted(self.focus_frame):
            self.focus_frame.hide()

    def eventFilter(self, watched, event, is_finalizing=sys.is_finalizing):
        if is_finalizing():
            return False
        if event.type() == QEvent.Polish and isinstance(watched, QComboBox):
            style_choice(watched)
        elif event.type() == QEvent.Show and watched.objectName() == "intaractChoicePopup":
            QTimer.singleShot(0, lambda: place_choice_popup(watched))
        elif event.type() == QEvent.FocusIn and isinstance(watched, QWidget):
            keyboard = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
            if keyboard and isinstance(watched, QAbstractButton) and not watched.property("intaractOwnFocus"):
                if self.focus_frame is None or sip.isdeleted(self.focus_frame):
                    self.focus_frame = KeyboardFocusFrame()
                self.focus_frame.setWidget(watched)
                self.focus_frame.show()
            else:
                self.hide_focus_frame()
        elif event.type() == QEvent.FocusOut:
            if self.focus_frame is not None and not sip.isdeleted(self.focus_frame) and self.focus_frame.widget() is watched:
                self.hide_focus_frame()
        return False


class SoftFocusStyle(QProxyStyle):
    def drawPrimitive(self, element, option, painter, widget=None):
        if element == QStyle.PE_FrameFocusRect:
            # Native focus rectangles follow the text bounds, not the control.
            # Keep labels untouched; keyboard focus is drawn by an outer frame.
            return
        super().drawPrimitive(element, option, painter, widget)


def install_widget_style(app):
    if not isinstance(app, QApplication):
        return
    installed = getattr(app, "_intaract_focus_style", None)
    if installed is not None:
        return installed
    app.setApplicationName("Intaract Map Desktop")
    app.setWindowIcon(QIcon(str(Path(RESOURCES_DIR) / "assets" / "ico.ico")))
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Intaract.Map.Desktop")
    # Give the proxy its own base style; QApplication owns its current style.
    base = QStyleFactory.create(app.style().objectName())
    style = SoftFocusStyle(base) if base is not None else SoftFocusStyle()
    app.setStyle(style)
    app._intaract_focus_style = style
    styler = ChoiceStyler(app)
    app.installEventFilter(styler)
    app._intaract_choice_styler = styler
    def detach_filter(app=app, styler=styler):
        # Qt can still dispatch destruction events after Python module teardown.
        try:
            app.removeEventFilter(styler)
        except RuntimeError:
            pass
    atexit.register(detach_filter)
    app.setStyleSheet(app.styleSheet() + """
        QMenu { background:white; color:#365747; border:1px solid #dfe8e1; padding:6px; }
        QMenu::item { padding:9px 22px 9px 14px; border-radius:6px; }
        QMenu::item:selected { background:#eff5f1; color:#24705a; }
        QMenu::separator { height:1px; background:#e8eee9; margin:5px 8px; }
        QToolTip { background:white; color:#365747; border:1px solid #dfe8e1; padding:5px 8px; }
    """)
    return style
