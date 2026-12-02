"""Small, redaction-first telemetry helpers for document-sensitive requests."""

import json
import logging
import re
from datetime import datetime, timezone
from secrets import token_hex


MAX_REQUEST_ID_LENGTH = 64
REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}\Z")
SAFE_FIELDS = frozenset({
    "request_id", "method", "route", "status", "actor_outcome", "duration_ms", "outcome",
    "identity_ref", "membership_id", "action", "timestamp", "job_id", "run_id", "stage",
    "progress", "retry_count", "failure_code", "queue_delay_ms", "correlation_id",
    "validation_state", "blocker_code", "parse_result_id", "job_duration_ms", "stage_duration_ms",
    "measurement_error", "severity", "component", "metric", "observed_value", "threshold",
    "runbook_ref", "alert_key", "page_count", "scan_status", "manual_review", "draft_p50_seconds",
    "draft_p95_seconds", "retry_rate", "manual_review_rate", "integration_revision", "credential_version",
    "mapping_revision", "snapshot_id", "preview_snapshot_id", "assessment_revision", "story_count", "diagnostic_count", "eligible",
    "succeeded_count", "failed_count", "uncertain_count", "intent_id", "attempt_id",
    "resolution", "evidence_code", "decision", "scenario_count", "blocked_count", "incomplete_count",
    "unsupported_approved", "unsupported_exported",
    "security_status", "security_control_count", "security_passed_count", "security_failed_count",
    "security_incomplete_count", "security_provider_count", "security_local_count",
    "acceptance_status", "recovery_evidence_source", "performance_evidence_source", "acceptance_correlation_id",
    "rpo_seconds", "rto_seconds", "target_status", "cohort_size", "numerator", "denominator", "owner", "remediation",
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
                "/pilot/release-checklist", "/health/live", "/health/ready", "/jobs", "/settings/jira"}:
        return path
    if re.fullmatch(r"/assessments/[0-9]{1,18}(?:/[a-z_]+)?", path):
        return re.sub(r"/[0-9]{1,18}", "/:id", path, count=1)
    if re.fullmatch(r"/sources/[0-9]{1,18}(?:/(?:original|preview|extract))?", path):
        return re.sub(r"/[0-9]{1,18}", "/:id", path, count=1)
    if re.fullmatch(r"/jobs/job_[a-f0-9]{32}", path):
        return "/jobs/:id"
    if re.fullmatch(r"/jobs/job_[a-f0-9]{32}/retry", path):
        return "/jobs/:id/retry"
    if re.fullmatch(r"/jira-previews/jprev_[a-f0-9]{32}", path):
        return "/jira-previews/:id"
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


def emit_jira_integration(logger, request_id_value, action, outcome, revision=None,
                          validation_state=None, failure_code=None, credential_version=None):
    """Emit bounded integration outcomes without sites, responses, headers, or secrets."""
    emit(logger, "jira.integration", request_id=request_id_value, action=action, outcome=outcome,
         integration_revision=revision, validation_state=validation_state,
         failure_code=failure_code, credential_version=credential_version)


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def lifecycle_measurements(job, stage=None):
    """Return bounded UTC lifecycle durations without exposing job content."""
    values = {"queue_delay_ms": None, "duration_ms": None, "job_duration_ms": None, "stage_duration_ms": None}
    errors = []
    job_times = {name: _timestamp(job.get(name)) for name in ("queued_at", "started_at", "completed_at")}
    if any(job.get(name) is not None and job_times[name] is None for name in job_times):
        errors.append("invalid_job_timestamp")
    if job.get("completed_at") is not None and job_times["started_at"] is None:
        errors.append("missing_job_timestamp")
    if job_times["queued_at"] and job_times["started_at"]:
        delay = (job_times["started_at"] - job_times["queued_at"]).total_seconds() * 1000
        if delay >= 0:
            values["queue_delay_ms"] = round(delay, 3)
        else:
            errors.append("invalid_queue_timestamp_order")
    if job_times["started_at"] and job_times["completed_at"]:
        duration = (job_times["completed_at"] - job_times["started_at"]).total_seconds() * 1000
        if duration >= 0:
            values["job_duration_ms"] = round(duration, 3)
            values["duration_ms"] = values["job_duration_ms"]
        else:
            errors.append("invalid_job_timestamp_order")
    if stage is not None:
        stage_times = {name: _timestamp(stage.get(name)) for name in ("started_at", "completed_at")}
        if any(stage.get(name) is not None and stage_times[name] is None for name in stage_times):
            errors.append("invalid_stage_timestamp")
        if stage.get("completed_at") is not None and stage_times["started_at"] is None:
            errors.append("missing_stage_timestamp")
        if stage_times["started_at"] and stage_times["completed_at"]:
            duration = (stage_times["completed_at"] - stage_times["started_at"]).total_seconds() * 1000
            if duration >= 0:
                values["stage_duration_ms"] = round(duration, 3)
            else:
                errors.append("invalid_stage_timestamp_order")
    if errors:
        values["measurement_error"] = ";".join(sorted(set(errors)))[:128]
    return values
