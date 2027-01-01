import io
import json
import logging
from agent_test_replay.safe_log import make_logger

def test_structured_logging_redacts_secrets():
    stream = io.StringIO()
    logger = make_logger("redact-test", stream)
    record = logging.LogRecord("redact-test", logging.INFO, "", 0, "run_finished", (), None)
    record.fields = {"run_id": "r1", "api_key": "never-print", "detail": "Bearer abc.def", "nested": {"password": "hidden"}}
    logger.handle(record)
    text = stream.getvalue()
    row = json.loads(text)
    assert row["run_id"] == "r1"
    assert row["api_key"] == "[REDACTED]"
    assert row["nested"]["password"] == "[REDACTED]"
    assert "never-print" not in text and "abc.def" not in text
