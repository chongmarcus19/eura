import json
import logging
import time

perf_logger = logging.getLogger("eura.perf")


class PerfTimer:
    """Structured latency timer emitting JSON to the eura.perf logger.

    Usage:
        with PerfTimer("intent_classification", user_id=uid):
            result = await classify_intents(...)

    Emits: {"op": "intent_classification", "user": "53aecb24", "ms": 42.3}
    """

    def __init__(self, operation: str, user_id: str = "", **meta):
        self.op = operation
        self.uid = user_id[:8] if user_id else ""
        self.meta = meta
        self._start = None

    def __enter__(self):
        self._start = time.monotonic()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        ms = (time.monotonic() - self._start) * 1000
        entry = {"op": self.op, "user": self.uid, "ms": round(ms, 1), **self.meta}
        if exc_type is not None:
            entry["error"] = True
        perf_logger.info(json.dumps(entry))
