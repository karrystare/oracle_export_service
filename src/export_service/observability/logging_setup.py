"""JSON-lines logging to stdout and a size-capped rotating file under var\\logs."""

import json
import logging
import sys
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from export_service.observability.request_context import request_id_var

LOG_FILE_NAME = "app.log"

# Attributes every LogRecord has; anything else was passed through `extra=` and is logged as a field.
_STANDARD_ATTRS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "request_id"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        request_id = getattr(record, "request_id", None)
        if request_id:
            entry["request_id"] = request_id
        for key, value in vars(record).items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str, ensure_ascii=False)


class RequestContextFilter(logging.Filter):
    """Stamps each record with the current request's ID, if there is one."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "request_id", None) is None:
            record.request_id = request_id_var.get()
        return True


class LoggingHandle:
    """The handlers installed by `configure_logging`; `close()` removes them again."""

    def __init__(self, logger: logging.Logger, handlers: list[logging.Handler], previous_level: int) -> None:
        self._logger = logger
        self._handlers = handlers
        self._previous_level = previous_level

    def close(self) -> None:
        for handler in self._handlers:
            self._logger.removeHandler(handler)
            handler.close()
        self._logger.setLevel(self._previous_level)


def configure_logging(logs_dir: Path, level: str, max_bytes: int, backups: int) -> LoggingHandle:
    root = logging.getLogger()
    formatter = JsonFormatter()
    context = RequestContextFilter()

    file_handler = RotatingFileHandler(
        logs_dir / LOG_FILE_NAME, maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
    )
    console_handler = logging.StreamHandler(sys.stdout)
    handlers: list[logging.Handler] = [file_handler, console_handler]
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(context)
        root.addHandler(handler)

    previous_level = root.level
    root.setLevel(level.upper())
    return LoggingHandle(root, handlers, previous_level)
