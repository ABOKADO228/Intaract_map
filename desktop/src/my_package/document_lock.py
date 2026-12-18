"""Short OS-backed transactions shared by all windows using the same data directory."""
import os
import threading


class DocumentLock:
    def __init__(self, owner):
        self.owner = owner
        self.thread = threading.RLock()
        self.depth = 0
        self.file = None

    def __enter__(self):
        self.thread.acquire()
        try:
            if self.depth == 0:
                self.file = (self.owner.directory / 'offline_points.lock').open('a+b')
                if self.file.seek(0, 2) == 0:
                    self.file.write(b'0')
                    self.file.flush()
                self.file.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(self.file.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.file.fileno(), fcntl.LOCK_EX)
                self.owner._reload()
            self.depth += 1
            return self
        except BaseException:
            if self.depth == 0 and self.file is not None:
                self.file.close()
                self.file = None
            self.thread.release()
            raise

    def __exit__(self, *_):
        self.depth -= 1
        try:
            if self.depth == 0:
                try:
                    self.file.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
                finally:
                    self.file.close()
                    self.file = None
        finally:
            self.thread.release()
