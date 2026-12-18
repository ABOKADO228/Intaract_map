from PyQt5.QtCore import QThread


class SyncWorker(QThread):
    def __init__(self, api, parent):
        super().__init__(parent)
        self.api = api

    def run(self):
        self.api.sync(cancel=self.isInterruptionRequested)
