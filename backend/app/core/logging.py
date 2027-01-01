"""日志层：按天写入带时间戳的文件 backend/data/logs/app-YYYY-MM-DD.log，同时输出到控制台。

- 文件按自然日切分，文件名带日期，方便按时间定位
- 同时捕获 uvicorn / httpx 之外的业务日志：HTTP 请求、路由决策、接口调用、LLM 异常等
"""

from __future__ import annotations

import logging
import sys
import threading
from datetime import datetime
from pathlib import Path

from app.config import LOG_DIR, settings

_lock = threading.Lock()
_configured = False


class DailyFileHandler(logging.Handler):
    """Write records to <directory>/<prefix>-YYYY-MM-DD.log, switching files at midnight."""

    def __init__(self, directory: Path, prefix: str = "app", encoding: str = "utf-8") -> None:
        super().__init__()
        self.directory = directory
        self.prefix = prefix
        self.encoding = encoding
        self._current_date: str | None = None

    def _path(self, date_str: str) -> Path:
        return self.directory / f"{self.prefix}-{date_str}.log"

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record) + "\n"
            date_str = datetime.now().strftime("%Y-%m-%d")
            with _lock:
                if date_str != self._current_date:
                    self.directory.mkdir(parents=True, exist_ok=True)
                    self._current_date = date_str
                with open(self._path(date_str), "a", encoding=self.encoding) as fh:
                    fh.write(msg)
        except Exception:
            self.handleError(record)


def setup_logging() -> None:
    """Configure root logger once (idempotent)."""
    global _configured
    if _configured:
        return

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    root = logging.getLogger()
    root.setLevel(settings.log_level)

    file_handler = DailyFileHandler(LOG_DIR, prefix="app")
    file_handler.setFormatter(fmt)
    file_handler.setLevel(logging.DEBUG)
    root.addHandler(file_handler)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    console.setLevel(settings.log_level)
    root.addHandler(console)

    # noisy third-party loggers
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
