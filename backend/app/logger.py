"""
logger.py — Centralised IST-aware rotating file logger for LeadGen OS.

Creates a daily log file at:
    <LEADGEN root>/logs/leadgen_YYYY-MM-DD.log

Rotation:  midnight IST (UTC+05:30)
Retention: 3 days  (older files deleted automatically)
Format:    2026-04-19 18:05:44 IST [INFO] engine.audit_engine: message…

Usage:
    from app.logger import setup_logging
    setup_logging()               # call once at startup in main.py

Every module that does `logging.getLogger(__name__)` will then automatically
write to both the rotating file AND stdout (uvicorn's console).
"""

from __future__ import annotations

import atexit
import logging
import os
import queue
import sys
from datetime import datetime, timezone, timedelta
from logging.handlers import QueueHandler, QueueListener, TimedRotatingFileHandler
from pathlib import Path


# ── IST timezone ──────────────────────────────────────────────────────────────
IST = timezone(timedelta(hours=5, minutes=30))


import re

# Redaction regular expressions
_RE_DB_URL = re.compile(r'([a-zA-Z0-9_+.-]+://[^:\s@]+:)([^@\s]+)(@)')
_RE_BEARER = re.compile(r'(Bearer\s+)[A-Za-z0-9._~+/-]+')
_RE_JWT = re.compile(r'eyJ[A-Za-z0-9-_]{10,}\.eyJ[A-Za-z0-9-_]{10,}\.[A-Za-z0-9-_]+')
_RE_KV_SECRETS = re.compile(r'(?i)(["\']?\b[a-zA-Z0-9_]*(?:password|passwd|pwd|secret|api[_-]?key|jwt[_-]?secret)\b["\']?)(\s*[:=]\s*)([\'"]?)([^\'",\s&]{1,})\3')


def redact_sensitive_text(text: str) -> str:
    """Redact passwords, database credentials, JWT secrets/tokens, and API keys from text."""
    try:
        if not isinstance(text, str):
            text = str(text)
        # Redact connection strings (postgresql+psycopg://user:password@host)
        text = _RE_DB_URL.sub(r'\1***\3', text)
        # Redact JWT tokens
        text = _RE_JWT.sub(r'eyJ***.[REDACTED_JWT]', text)
        # Redact Bearer tokens
        text = _RE_BEARER.sub(r'\1***', text)
        # Redact key-value secrets (e.g., password="secret123", api_key: "abc")
        text = _RE_KV_SECRETS.sub(r'\1\2\3***\3', text)
        return text
    except Exception:
        return "[LOG REDACTION FAILED — SANITIZED]"


class _ISTFormatter(logging.Formatter):
    """Formats log timestamps in Indian Standard Time (IST / UTC+5:30) and redacts sensitive credentials."""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:  # noqa: N802
        ist_dt = datetime.fromtimestamp(record.created, tz=IST)
        if datefmt:
            return ist_dt.strftime(datefmt)
        return ist_dt.strftime("%Y-%m-%d %H:%M:%S IST")

    def format(self, record: logging.LogRecord) -> str:
        # Prefix each line with IST timestamp
        record.asctime = self.formatTime(record)
        formatted = super().format(record)
        return redact_sensitive_text(formatted)


_LOG_QUEUE: queue.SimpleQueue | None = None
_LOG_LISTENER: QueueListener | None = None
MAX_LOG_FILE_BYTES: int = 5 * 1024 * 1024  # 5 MB cap per log file


class _ISTRotatingHandler(TimedRotatingFileHandler):
    """
    Rotates the log file at midnight IST OR when the active file reaches
    `maxBytes` (5 MB), keeping at most `backupCount` rotated files so logs
    never grow unboundedly or slow down the server.
    """

    def __init__(self, log_dir: Path, max_bytes: int = MAX_LOG_FILE_BYTES, backup_count: int = 5) -> None:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "leadgen.log"
        self.maxBytes = max_bytes
        super().__init__(
            filename=str(log_path),
            when="midnight",      # rotate at midnight IST
            interval=1,           # every 1 day
            backupCount=backup_count,
            encoding="utf-8",
            delay=False,
        )
        self.suffix = "%Y-%m-%d"
        self.namer = self._ist_namer

    @staticmethod
    def _ist_namer(default_name: str) -> str:
        """Rename rotated file to leadgen_YYYY-MM-DD[_HHMMSS].log using IST date."""
        base_dir = os.path.dirname(default_name)
        ist_now = datetime.now(tz=IST)
        candidate = os.path.join(base_dir, f"leadgen_{ist_now.strftime('%Y-%m-%d')}.log")
        if os.path.exists(candidate):
            candidate = os.path.join(base_dir, f"leadgen_{ist_now.strftime('%Y-%m-%d_%H%M%S')}.log")
        return candidate

    def shouldRollover(self, record: logging.LogRecord) -> int:  # noqa: N802
        if super().shouldRollover(record):
            return 1
        if self.maxBytes > 0:
            if self.stream is None:
                self.stream = self._open()
            try:
                self.stream.seek(0, 2)
                if self.stream.tell() >= self.maxBytes:
                    return 1
            except Exception:
                pass
        return 0

    def getFilesToDelete(self) -> list[str]:  # noqa: N802
        dir_name = os.path.dirname(self.baseFilename)
        try:
            files = [
                os.path.join(dir_name, f)
                for f in os.listdir(dir_name)
                if f.startswith("leadgen_") and f.endswith(".log")
            ]
        except OSError:
            return []
        files.sort(key=lambda p: os.path.getmtime(p))
        if len(files) <= self.backupCount:
            return []
        return files[: len(files) - self.backupCount]

    def computeRollover(self, current_time: float) -> float:
        """Compute rollover at midnight IST instead of local time."""
        ist_now = datetime.fromtimestamp(current_time, tz=IST)
        midnight = ist_now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        return midnight.timestamp()


# ── Public API ────────────────────────────────────────────────────────────────

def setup_logging(log_dir: Path | None = None) -> None:
    """
    Configure the root Python logger with a non-blocking QueueHandler +
    background QueueListener writing to:
    - A size-and-time rotating IST-aware file handler  →  logs/leadgen*.log (5 MB cap)
    - A stream handler                                 →  stdout (uvicorn console)

    Call exactly once from main.py before the FastAPI app starts.
    """
    global _LOG_QUEUE, _LOG_LISTENER

    if log_dir is None:
        project_root = Path(__file__).resolve().parents[2]
        log_dir = project_root / "logs"

    root = logging.getLogger()
    root.setLevel(logging.INFO)

    # Avoid adding duplicate queue handlers if setup_logging is called more than once
    if any(isinstance(h, QueueHandler) for h in root.handlers):
        return

    fmt = _ISTFormatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )

    file_handler = _ISTRotatingHandler(log_dir)
    file_handler.setFormatter(fmt)
    file_handler.setLevel(logging.INFO)

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(fmt)
    console_handler.setLevel(logging.INFO)

    _LOG_QUEUE = queue.SimpleQueue()
    queue_handler = QueueHandler(_LOG_QUEUE)
    root.handlers.clear()
    root.addHandler(queue_handler)

    _LOG_LISTENER = QueueListener(_LOG_QUEUE, file_handler, console_handler, respect_handler_level=True)
    _LOG_LISTENER.start()
    atexit.register(shutdown_logging)

    # Silence noisy third-party loggers
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    logging.getLogger(__name__).info(
        "Logging initialised -> %s [async queue, 5 MB max/file, 5 backups, IST midnight]",
        log_dir / "leadgen.log",
    )


def shutdown_logging() -> None:
    """Flush and stop the background log listener cleanly on exit."""
    global _LOG_LISTENER
    if _LOG_LISTENER is not None:
        try:
            _LOG_LISTENER.stop()
        except Exception:
            pass
        _LOG_LISTENER = None


def get_log_dir() -> Path:
    """Return the resolved log directory path."""
    project_root = Path(__file__).resolve().parents[2]
    return project_root / "logs"
