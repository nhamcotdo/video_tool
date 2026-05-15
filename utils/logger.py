import logging
import queue
from datetime import datetime
from typing import Callable, Optional


class GUILogger:
    """Logger gửi log vào GUI queue và file cùng lúc."""

    def __init__(self, log_queue: queue.Queue, log_file: Optional[str] = None):
        self.queue = log_queue
        self._setup_file_logger(log_file)

    def _setup_file_logger(self, log_file: Optional[str]):
        self.file_logger = logging.getLogger("VideoFactory")
        self.file_logger.setLevel(logging.DEBUG)
        if not self.file_logger.handlers:
            if log_file:
                fh = logging.FileHandler(log_file, encoding="utf-8")
                fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
                self.file_logger.addHandler(fh)
            sh = logging.StreamHandler()
            sh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
            self.file_logger.addHandler(sh)

    def _emit(self, level: str, message: str):
        timestamp = datetime.now().strftime("%H:%M:%S")
        entry = {"time": timestamp, "level": level, "message": message}
        try:
            self.queue.put_nowait(entry)
        except queue.Full:
            pass
        getattr(self.file_logger, level.lower(), self.file_logger.info)(message)

    def info(self, msg: str):
        self._emit("INFO", msg)

    def success(self, msg: str):
        self._emit("SUCCESS", f"✓ {msg}")

    def warning(self, msg: str):
        self._emit("WARNING", f"⚠ {msg}")

    def error(self, msg: str):
        self._emit("ERROR", f"✗ {msg}")

    def step(self, msg: str):
        self._emit("STEP", f"▶ {msg}")
