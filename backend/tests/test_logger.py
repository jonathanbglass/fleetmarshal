"""Tests for common.logger — structured JSON CloudWatch logging."""
import json
import logging
import os

import pytest

from common import logger as logger_mod
from common.logger import get_logger


@pytest.fixture(autouse=True)
def reset_logger_config(monkeypatch):
    """Ensure each test starts with a clean root logger configuration."""
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    logger_mod._CONFIGURED = False
    root = logging.getLogger()
    root.handlers.clear()
    yield
    logger_mod._CONFIGURED = False
    root.handlers.clear()


def test_info_emits_json_with_structured_fields(capsys):
    log = get_logger("unit.test")
    log.info("scan started", connectionId="conn-1", tenantId="ten-9")
    out = capsys.readouterr().out.strip()
    payload = json.loads(out)
    assert payload["level"] == "INFO"
    assert payload["message"] == "scan started"
    assert payload["connectionId"] == "conn-1"
    assert payload["tenantId"] == "ten-9"
    assert payload["logger"] == "unit.test"
    assert "timestamp" in payload


def test_exception_includes_traceback(capsys):
    log = get_logger("unit.test")
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        log.exception("worker failed", jobId="job-42")
    out = capsys.readouterr().out.strip()
    payload = json.loads(out)
    assert payload["level"] == "ERROR"
    assert payload["jobId"] == "job-42"
    assert "RuntimeError: boom" in payload.get("exception", "")


def test_log_level_env_gates_debug(capsys, monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    logger_mod._CONFIGURED = False
    logging.getLogger().handlers.clear()

    log = get_logger("unit.level")
    log.debug("hidden")
    log.warning("visible", code=123)
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1
    payload = json.loads(out[0])
    assert payload["level"] == "WARNING"
    assert payload["code"] == 123
