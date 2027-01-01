import json
import logging
import re
from datetime import datetime, timezone

_SECRET = re.compile(r"(api[_-]?key|token|password|secret|authorization|email|phone)", re.I)
_BEARER = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]+=*")

def redact(value):
    if isinstance(value, dict):
        return {str(k): "[REDACTED]" if _SECRET.search(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return _BEARER.sub("Bearer [REDACTED]", value)
    return value

class JsonFormatter(logging.Formatter):
    def format(self, record):
        data = {"timestamp": datetime.now(timezone.utc).isoformat(), "level": record.levelname,
                "event": record.getMessage(), "logger": record.name}
        data.update(getattr(record, "fields", {}))
        return json.dumps(redact(data), ensure_ascii=False, separators=(",", ":"))

def make_logger(name="agent_test_replay", stream=None):
    logger = logging.getLogger(name)
    logger.handlers.clear()
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    return logger
