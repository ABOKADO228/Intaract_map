"""Initialize shared Qt WebEngine resources before importing browser widgets."""
import os
import sys


def initialize_qt():
    headless = os.environ.get("QT_QPA_PLATFORM", "").split(":", 1)[0] in {"offscreen", "minimal"}
    if headless and sys.platform == "win32":
        import ctypes
        # The Windows platform plugin normally initializes COM. Offscreen does not.
        result = ctypes.windll.ole32.CoInitializeEx(None, 2)
        if result not in (0, 1, -2147417850):  # Already initialized in another apartment is fine.
            raise RuntimeError(f"COM initialization failed: {result:#x}")

    from PyQt5.QtCore import QCoreApplication, Qt
    if QCoreApplication.instance() is not None:
        return
    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    if headless or os.environ.get("QT_OPENGL") == "software":
        QCoreApplication.setAttribute(Qt.AA_UseSoftwareOpenGL)
    from PyQt5.QtWebEngine import QtWebEngine
    QtWebEngine.initialize()
