import os
import sys
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/my_package"))
from PyQt5.QtCore import QCoreApplication, QEvent, QRect, Qt
from PyQt5.QtGui import QIcon, QPainter, QPixmap
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QCheckBox, QComboBox, QPushButton, QStyle, QStyleFactory, QStyleOptionFocusRect, QVBoxLayout, QWidget
from widget_style import ChoiceDelegate, SoftFocusStyle, install_widget_style
from config import RESOURCES_DIR


class WidgetStyleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Other UI suites share QApplication and defer widget destruction.
        # Finish that cleanup before replacing the process-wide style here.
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        cls.app.processEvents()

    def test_native_focus_does_not_draw_over_button_text(self):
        style = SoftFocusStyle(QStyleFactory.create("Fusion"))
        option = QStyleOptionFocusRect()
        option.rect = QRect(1, 1, 62, 22)
        image = QPixmap(64, 24)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        style.drawPrimitive(QStyle.PE_FrameFocusRect, option, painter)
        painter.end()
        pixels = image.toImage()
        self.assertTrue(all(pixels.pixelColor(x, y).alpha() == 0 for x in range(64) for y in range(24)))

    def test_keyboard_focus_is_outside_button_and_mouse_focus_has_no_frame(self):
        install_widget_style(self.app)
        window = QWidget()
        layout = QVBoxLayout(window)
        first, second = QPushButton("Добавить точку"), QPushButton("Меню")
        layout.addWidget(first); layout.addWidget(second)
        window.show()
        self.app.processEvents()
        second.setFocus(Qt.MouseFocusReason)
        first.setFocus(Qt.TabFocusReason)
        self.app.processEvents()
        frame = self.app._intaract_choice_styler.focus_frame
        self.assertIs(frame.widget(), first)
        self.assertTrue(frame.isVisible())
        self.assertGreaterEqual(frame.width(), first.width())
        second.setFocus(Qt.MouseFocusReason)
        self.app.processEvents()
        self.assertFalse(frame.isVisible())
        window.close()

    def test_installation_is_shared_and_keyboard_controls_remain_operable(self):
        style = install_widget_style(self.app)
        self.assertIs(install_widget_style(self.app), style)
        self.assertIs(self.app._intaract_focus_style, style)
        checkbox = QCheckBox("Сохранить вход")
        checkbox.show()
        checkbox.setFocus(Qt.TabFocusReason)
        QTest.keyClick(checkbox, Qt.Key_Space)
        self.assertTrue(checkbox.isChecked())
        checkbox.close()

    def test_windows_inherit_the_release_icon(self):
        install_widget_style(self.app)
        window = QWidget()
        self.addCleanup(window.close)
        expected = QIcon(str(Path(RESOURCES_DIR) / "assets" / "ico.ico"))
        self.assertFalse(expected.isNull())
        for size in [16, 32, 48, 256]:
            self.assertEqual(window.windowIcon().pixmap(size, size).toImage(), expected.pixmap(size, size).toImage())

    def test_choice_popup_preserves_values_selection_signals_and_escape(self):
        install_widget_style(self.app)
        combo = QComboBox()
        combo.addItem("Анализ данных", "analyze")
        combo.addItem("Добавить точки", "create")
        combo.show()
        self.app.processEvents()
        self.assertIsInstance(combo.itemDelegate(), ChoiceDelegate)
        activated = []
        combo.activated[int].connect(activated.append)
        combo.showPopup()
        QTest.keyClick(combo.view(), Qt.Key_Down)
        QTest.keyClick(combo.view(), Qt.Key_Return)
        self.assertEqual(combo.currentData(), "create")
        self.assertEqual(activated, [1])
        combo.showPopup()
        QTest.keyClick(combo.view(), Qt.Key_Up)
        QTest.keyClick(combo.view(), Qt.Key_Escape)
        self.assertEqual(combo.currentData(), "create")
        self.assertEqual(activated, [1])
        combo.close()


if __name__ == "__main__":
    unittest.main()
