"""Central logging setup with rotation and secret redaction."""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path
from typing import Iterable

from config import Settings

ROOT_LOGGER_NAME = "discord_manager"
_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_MAX_BYTES = 1 * 1024 * 1024
_BACKUP_COUNT = 2


class RedactingFormatter(logging.Formatter):
    """Formatter that replaces configured secrets before a record is written."""

    def __init__(self, fmt: str, datefmt: str, secrets: Iterable[str] = ()) -> None:
        super().__init__(fmt=fmt, datefmt=datefmt)
        self._secrets = tuple(secret for secret in secrets if len(secret) >= 8)

    def format(self, record: logging.LogRecord) -> str:
        output = super().format(record)
        for secret in self._secrets:
            if secret in output:
                output = output.replace(secret, "[REDACTED]")
        return output


def _configure_console_stream() -> None:
    """Best-effort UTF-8 console output across Linux and Windows."""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _remove_handlers(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # pragma: no cover - defensive cleanup
            pass


def _rotating_handler(
    path: Path, formatter: logging.Formatter, level: int
) -> logging.Handler:
    handler = logging.handlers.RotatingFileHandler(
        path,
        maxBytes=_MAX_BYTES,
        backupCount=_BACKUP_COUNT,
        encoding="utf-8",
        delay=False,
    )
    handler.setLevel(level)
    handler.setFormatter(formatter)
    return handler


def configure_logging(settings: Settings) -> logging.Logger:
    """Configure console, application, error and dashboard log sinks.

    Safe to call more than once (for example from tests): previous handlers
    owned by this application are closed and replaced.
    """

    _configure_console_stream()
    log_dir = Path(settings.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    formatter = RedactingFormatter(_LOG_FORMAT, _DATE_FORMAT, settings.secrets)
    level = getattr(logging, settings.log_level, logging.INFO)

    root = logging.getLogger()
    _remove_handlers(root)
    root.setLevel(level)

    console = logging.StreamHandler(stream=sys.stdout)
    console.setLevel(level)
    console.setFormatter(formatter)
    root.addHandler(console)

    app_handler = _rotating_handler(log_dir / "app.log", formatter, level)
    root.addHandler(app_handler)

    error_handler = _rotating_handler(
        log_dir / "error.log", formatter, logging.ERROR
    )
    root.addHandler(error_handler)

    # Namespaced dashboard logger gets an additional dedicated log file while
    # still propagating to the application and error logs above.
    app_logger = logging.getLogger(ROOT_LOGGER_NAME)
    app_logger.setLevel(level)
    app_logger.propagate = True
    _remove_handlers(app_logger)

    dashboard_logger = logging.getLogger(f"{ROOT_LOGGER_NAME}.dashboard")
    dashboard_logger.setLevel(level)
    dashboard_logger.propagate = True
    _remove_handlers(dashboard_logger)
    dashboard_handler = _rotating_handler(
        log_dir / "dashboard.log", formatter, logging.INFO
    )
    dashboard_logger.addHandler(dashboard_handler)

    # discord.py and httpx are chatty at INFO; warnings and errors are still captured.
    logging.getLogger("discord").setLevel(logging.WARNING)
    logging.getLogger("discord.http").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    return app_logger


def get_logger(name: str = "") -> logging.Logger:
    """Return a namespaced application logger."""

    if not name:
        return logging.getLogger(ROOT_LOGGER_NAME)
    if name.startswith(f"{ROOT_LOGGER_NAME}."):
        return logging.getLogger(name)
    return logging.getLogger(f"{ROOT_LOGGER_NAME}.{name}")
