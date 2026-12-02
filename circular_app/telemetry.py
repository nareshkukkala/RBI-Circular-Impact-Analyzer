"""Small, redaction-first telemetry helpers for document-sensitive requests."""

import json
import logging
import re
from secrets import token_hex


MAX_REQUEST_ID_LENGTH = 64
REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}\Z")
SAFE_FIELDS = frozenset({
    "request_id", "method", "route", "status", "actor_outcome", "duration_ms", "outcome",
    "identity_ref", "membership_id", "action", "timestamp", "job_id", "run_id", "stage",
    "progress", "retry_count", "failure_code", "queue_delay_ms", "correlation_id",
    "validation_state", "blocker_code", "parse_result_id",
})


def request_id(value):
    """Return a bounded caller ID or a fresh opaque ID."""
    if isinstance(value, str) and REQUEST_ID.fullmatch(value):
        return value
    return token_hex(16)


def safe_route(path):
    """Keep arbitrary PATH_INFO values out of operational logs."""
    if not isinstance(path, str) or len(path) > 128:
        return "/unmatched"
    if path in {"/", "/logout", "/assessments", "/catalog", "/catalog/profile",
                "/catalog/baseline", "/catalog/baseline_pdf", "/pilot",
                "/health/live", "/health/ready", "/jobs"}:
        return path
    if re.fullmatch(r"/assessments/[0-9]{1,18}(?:/[a-z_]+)?", path):
        return re.sub(r"/[0-9]{1,18}", "/:id", path, count=1)
    if re.fullmatch(r"/sources/[0-9]{1,18}(?:/(?:original|preview|extract))?", path):
        return re.sub(r"/[0-9]{1,18}", "/:id", path, count=1)
    if re.fullmatch(r"/jobs/job_[a-f0-9]{32}", path):
        return "/jobs/:id"
    if re.fullmatch(r"/jobs/job_[a-f0-9]{32}/retry", path):
        return "/jobs/:id/retry"
    return "/unmatched"


def configure_logging():
    """Return a logger that emits one JSON object per operational event."""
    logger = logging.getLogger("circular_app.operations")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    return logger


def emit(logger, event, **fields):
    if logger is None:
        return
    payload = {"event": event, **{key: value for key, value in fields.items() if key in SAFE_FIELDS}}
    logger.info(json.dumps(payload, sort_keys=True, separators=(",", ":")))


def emit_request(logger, request_id_value, method, route, status, actor_outcome, duration_ms):
    emit(
        logger,
        "request.completed",
        request_id=request_id_value,
        method=method,
        route=safe_route(route),
        status=status,
        actor_outcome=actor_outcome,
        duration_ms=round(duration_ms, 3),
    )


def emit_authentication(logger, request_id_value, identity_ref, outcome, timestamp):
    """Emit only the safe fields allowed for an authentication event."""
    emit(
        logger,
        "authentication.completed",
        identity_ref=identity_ref or "unknown",
        outcome=outcome,
        request_id=request_id_value,
        timestamp=timestamp,
    )
