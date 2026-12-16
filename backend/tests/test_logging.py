"""Tests for structured JSON logging output."""

import json
import logging

from app.core.logging import StructuredJsonFormatter


def test_structured_json_formatter_emits_valid_json() -> None:
    """Formatter produces parseable single-line JSON with expected metadata fields."""
    formatter = StructuredJsonFormatter(app_env="testing")
    record = logging.LogRecord(
        name="app.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=12,
        msg="Structured test event",
        args=(),
        exc_info=None,
    )
    record.component = "health"

    rendered = formatter.format(record)
    parsed = json.loads(rendered)

    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "app.test"
    assert parsed["env"] == "testing"
    assert parsed["message"] == "Structured test event"
    assert parsed["component"] == "health"
    assert "timestamp" in parsed
