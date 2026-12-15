"""
Structured CloudWatch-friendly logging for FleetMarshal Lambdas.

Lambda captures stdout/stderr into /aws/lambda/<function>. Emitting one JSON
object per line makes CloudWatch Logs Insights queries reliable, e.g.:

    fields @timestamp, level, message, connectionId, tenantId
    | filter level = "ERROR"
    | sort @timestamp desc

Usage:
    from common.logger import get_logger
    log = get_logger(__name__)
    log.info("scan_worker started", connectionId=connection_id, tenantId=tenant_id)
    log.exception("scan_worker failed", connectionId=connection_id)
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Any


_CONFIGURED = False


class JsonFormatter(logging.Formatter):
    """Emit a single JSON object per log record (CloudWatch Logs Insights friendly)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        # Extra fields attached via LoggerAdapter / logger.info(..., extra={...})
        # or keyword-style helpers below.
        for key, value in getattr(record, "fm_fields", {}).items():
            if key not in payload and value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        try:
            return json.dumps(payload, default=str)
        except Exception:
            return f"{payload.get('level')}: {payload.get('message')}"


class FleetMarshalLogger(logging.LoggerAdapter):
    """LoggerAdapter that accepts structured kwargs as searchable fields."""

    def process(self, msg, kwargs):
        extra = dict(kwargs.pop("extra", {}) or {})
        fm_fields = dict(extra.get("fm_fields") or {})
        # Pull known structured kwargs out of logging kwargs
        reserved = {"exc_info", "stack_info", "stacklevel", "extra"}
        for key in list(kwargs.keys()):
            if key in reserved:
                continue
            fm_fields[key] = kwargs.pop(key)
        extra["fm_fields"] = fm_fields
        kwargs["extra"] = extra
        return msg, kwargs


def _configure_root() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    level_name = (os.environ.get("LOG_LEVEL") or "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    # Replace default handlers so we don't double-log with the Lambda runtime logger.
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    _CONFIGURED = True


def get_logger(name: str | None = None) -> FleetMarshalLogger:
    """Return a structured logger for the given module name."""
    _configure_root()
    base = logging.getLogger(name or "fleetmarshal")
    return FleetMarshalLogger(base, {})
