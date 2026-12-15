"""Logging and tracing.

- JSON logs: one line per request on the `app.requests` logger (stdout and a file),
  plus DEBUG lines per tool call. Secrets are redacted before anything is written.
- LangSmith: LangChain and LangGraph send traces by themselves when the LANGSMITH_*
  variables are in the process environment. Settings are read from .env, which is
  not exported, so `configure_tracing` copies them into the environment.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from app.config import ROOT, Settings

REQUEST_LOGGER = "app.requests"
_SECRET_WORDS = ("password", "token", "api_key", "apikey", "authorization", "secret", "jwt")
_configured = False

def redact(value: Any) -> Any:
    """Copy of `value` with every field whose name looks secret replaced by '***'."""
    if isinstance(value, dict):
        return {
            key: "***" if any(w in str(key).lower() for w in _SECRET_WORDS) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(item) for item in value]
    return value

class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        entry.update(redact(getattr(record, "fields", {})))
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)

def setup_logging(settings: Settings) -> None:
    """JSON logs for the `app` loggers, to stdout and a rotating file. Idempotent."""
    global _configured
    if _configured:
        return
    logger = logging.getLogger("app")
    logger.setLevel(settings.log_level.upper())
    logger.propagate = False
    formatter = JsonFormatter()
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    logger.addHandler(stream)
    if settings.log_file:
        path = Path(settings.log_file)
        path = path if path.is_absolute() else ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            path, maxBytes=5_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    _configured = True

def log_request(fields: dict[str, Any]) -> None:
    logging.getLogger(REQUEST_LOGGER).info("request", extra={"fields": fields})

def configure_tracing(settings: Settings) -> bool:
    """Export LangSmith settings so LangChain picks them up. Returns whether tracing is on.

    Missing key: tracing stays off and the app runs normally.
    """
    key = settings.langsmith_api_key.get_secret_value() if settings.langsmith_api_key else ""
    enabled = settings.langsmith_tracing and bool(key)
    if settings.langsmith_tracing and not key:
        logging.getLogger("app").warning("LANGSMITH_TRACING is on but LANGSMITH_API_KEY is empty")
    os.environ["LANGSMITH_TRACING"] = "true" if enabled else "false"
    if enabled:
        os.environ["LANGSMITH_API_KEY"] = key
        os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    return enabled
