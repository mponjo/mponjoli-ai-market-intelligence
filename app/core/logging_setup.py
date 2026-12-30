"""Logging with secret sanitisation.

Every record passes through ``SecretFilter`` which masks Anthropic keys,
passwords and similar tokens before anything reaches the console or log file.
"""
from __future__ import annotations

import logging
import re
from collections import deque
from logging.handlers import RotatingFileHandler

from app.config import LOG_DIR

_PATTERNS = [
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{6,}"), "sk-ant-***"),
    (re.compile(r"(?i)(password|passwd|pwd|api[_-]?key|x-api-key|authorization)\s*[=:]\s*\S+"), r"\1=***"),
]

RECENT_ERRORS: deque[dict] = deque(maxlen=100)


def sanitize(text: str) -> str:
    for pat, repl in _PATTERNS:
        text = pat.sub(repl, text)
    return text


class SecretFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover
            return True
        record.msg = sanitize(msg)
        record.args = ()
        if record.levelno >= logging.WARNING:
            RECENT_ERRORS.append({"level": record.levelname, "logger": record.name,
                                  "message": record.msg, "time": record.created})
        return True


_configured = False


def setup_logging(level: int = logging.INFO, to_file: bool = True) -> None:
    global _configured
    if _configured:
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(level)
    flt = SecretFilter()
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.addFilter(flt)
    root.addHandler(console)
    if to_file:
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            fh = RotatingFileHandler(LOG_DIR / "app.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
            fh.setFormatter(fmt)
            fh.addFilter(flt)
            root.addHandler(fh)
        except OSError:
            root.warning("Could not create log file; logging to console only")
    _configured = True
