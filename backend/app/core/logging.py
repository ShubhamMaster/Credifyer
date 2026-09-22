"""Logging configuration.

Human-readable by default, switchable to single-line JSON for production log
aggregation via `LOG_JSON=true`.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

from app.core.config import settings

# ANSI colours, applied only when stdout is a real terminal.
_COLOURS = {
    "DEBUG": "\033[36m",
    "INFO": "\033[32m",
    "WARNING": "\033[33m",
    "ERROR": "\033[31m",
    "CRITICAL": "\033[1;31m",
}
_RESET = "\033[0m"
_DIM = "\033[2m"


class ConsoleFormatter(logging.Formatter):
    """Aligned, optionally coloured console output."""

    def __init__(self, use_colour: bool) -> None:
        super().__init__(datefmt="%H:%M:%S")
        self.use_colour = use_colour

    def format(self, record: logging.LogRecord) -> str:
        timestamp = self.formatTime(record, self.datefmt)
        level = record.levelname
        name = record.name.replace("app.", "")
        message = record.getMessage()

        if self.use_colour:
            colour = _COLOURS.get(level, "")
            line = (
                f"{_DIM}{timestamp}{_RESET} "
                f"{colour}{level:<8}{_RESET} "
                f"{_DIM}{name:<28}{_RESET} {message}"
            )
        else:
            line = f"{timestamp}  {level:<8}  {name:<28}  {message}"

        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


class JSONFormatter(logging.Formatter):
    """One JSON object per line, for log aggregation."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        # Carry through anything attached via logger.info(..., extra={...}).
        standard = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__)
        standard |= {"message", "asctime", "taskName"}
        for key, value in record.__dict__.items():
            if key not in standard and not key.startswith("_"):
                payload[key] = value

        return json.dumps(payload, default=str)


def configure_logging() -> None:
    """Install the configured handler on the root logger."""
    handler = logging.StreamHandler(sys.stdout)

    if settings.LOG_JSON:
        handler.setFormatter(JSONFormatter())
    else:
        handler.setFormatter(ConsoleFormatter(use_colour=sys.stdout.isatty()))

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(settings.LOG_LEVEL)

    # Third-party loggers that are noisy at INFO and say nothing useful.
    for noisy in (
        "httpx",
        "httpcore",
        "python_multipart",
        "PIL",
        "matplotlib",
        "urllib3",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    # Uvicorn installs its own handlers; route them through ours instead so
    # access logs and application logs share one format.
    for uvicorn_logger in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(uvicorn_logger)
        logger.handlers.clear()
        logger.propagate = True

    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.DATABASE_ECHO else logging.WARNING
    )
