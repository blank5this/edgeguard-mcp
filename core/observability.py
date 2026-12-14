import json
import logging
import time
import uuid
from typing import Any


def get_logger(name: str = "edgeguard") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


logger = get_logger()


def new_trace_id() -> str:
    return uuid.uuid4().hex[:12]


def log_event(
    trace_id: str,
    event: str,
    tool: str,
    status: str,
    duration_ms: float = 0.0,
    detail: Any = None,
) -> None:
    payload = {
        "ts": round(time.time(), 3),
        "trace_id": trace_id,
        "event": event,
        "tool": tool,
        "status": status,
        "duration_ms": round(duration_ms, 2),
        "detail": detail,
    }
    logger.info(json.dumps(payload, ensure_ascii=False))
