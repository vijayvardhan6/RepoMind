"""Unit tests for structured logging formatters and request-ID context."""

import json
import logging

from repomind.core.logging import ConsoleFormatter, JsonFormatter, request_id_ctx


def _make_record(msg: str = "hello") -> logging.LogRecord:
    return logging.LogRecord(
        name="repomind.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg=msg,
        args=(),
        exc_info=None,
    )


def test_json_formatter_includes_request_id() -> None:
    formatter = JsonFormatter()
    token = request_id_ctx.set("req-123")
    try:
        output = formatter.format(_make_record("structured test"))
    finally:
        request_id_ctx.reset(token)

    parsed = json.loads(output)
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "repomind.test"
    assert parsed["message"] == "structured test"
    assert parsed["request_id"] == "req-123"
    assert "timestamp" in parsed


def test_console_formatter_includes_message_and_request_id() -> None:
    formatter = ConsoleFormatter()
    token = request_id_ctx.set("req-abc")
    try:
        output = formatter.format(_make_record("console test"))
    finally:
        request_id_ctx.reset(token)

    assert "INFO" in output
    assert "[req=req-abc]" in output
    assert "console test" in output
