"""Embedded views render packaged pages; external links use the system browser."""
from pathlib import Path
from PyQt5.QtCore import QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWebEngineWidgets import QWebEnginePage
from config import RESOURCES_DIR


class LocalWebPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, navigation_type, main_frame):
        if url.scheme() in ('http', 'https'):
            if main_frame and navigation_type == QWebEnginePage.NavigationTypeLinkClicked:
                QDesktopServices.openUrl(url)
            return False
        if url.scheme() == 'file':
            if url.host() or url.toLocalFile().startswith(('\\\\', '//')):
                return False
            return Path(url.toLocalFile()).resolve().is_relative_to(Path(RESOURCES_DIR).resolve())
        return url.scheme() in ('data', 'qrc', 'about')


def harden_view(view):
    if isinstance(view.page(), QWebEnginePage):
        view.setPage(LocalWebPage(view))
