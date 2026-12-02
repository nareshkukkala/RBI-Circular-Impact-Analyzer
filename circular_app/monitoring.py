"""Content-free processing health metrics and deterministic operator alerts."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from math import ceil, isfinite
from statistics import median
import re

from .authorization import require_context
from .telemetry import lifecycle_measurements


RUNBOOK_REF = "deployment/staging/RUNBOOK.md#processing-alerts"
MIN_COHORT = 2
DEFAULT_THRESHOLDS = {
    "draft_p95_seconds": 300.0,
    "failure_rate_percent": 10.0,
    "retry_rate_percent": 20.0,
    "stuck_seconds": 900.0,
}
_SAFE_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_SAFE_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/#-]{0,255}\Z")


class MonitoringError(ValueError):
    """A monitoring threshold or safe alert record is invalid."""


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


def _percentile(values, percentile):
    values = sorted(values)
    if not values:
        return None
    return values[max(0, ceil(len(values) * percentile) - 1)]


def _safe_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(float(value))


def validate_thresholds(thresholds=None):
    """Validate an internal evaluation set; the operator surface uses defaults."""
    values = dict(DEFAULT_THRESHOLDS if thresholds is None else thresholds)
    if set(values) != set(DEFAULT_THRESHOLDS):
        raise MonitoringError("The processing threshold set is incomplete.")
    if any(not _safe_number(value) or float(value) <= 0 for value in values.values()):
        raise MonitoringError("Processing thresholds must be finite positive numbers.")
    return {key: float(value) for key, value in values.items()}


class ProcessingMonitor:
    def __init__(self, store, clock=None):
        self.store = store
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def metrics(self, context=None):
        current = require_context(context, self.store)
        now = self.clock()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now = now.astimezone(timezone.utc)
        with closing(self.store.connect()) as db:
            jobs = [dict(row) for row in db.execute(
                "SELECT * FROM durable_job WHERE workspace_key=? ORDER BY created_at, job_id",
                (self.store.workspace_key,),
            )]
            stages = [dict(row) for row in db.execute(
                "SELECT s.* FROM durable_job_stage AS s JOIN durable_job AS j ON j.job_id=s.job_id "
                "WHERE j.workspace_key=? ORDER BY s.created_at, s.job_id, s.stage",
                (self.store.workspace_key,),
            )]
            observations = [dict(row) for row in db.execute(
                "SELECT metric, quality, assisted_seconds, source_pages, baseline_pages, numerator, denominator "
                "FROM pilot_observation WHERE workspace_key=? ORDER BY id",
                (self.store.workspace_key,),
            )]

        terminal = [job for job in jobs if job["status"] in {"completed", "failed", "blocked"}]
        failed = [job for job in terminal if job["status"] == "failed"]
        retried = [job for job in jobs if int(job["retry_count"] or 0) > 0 or job.get("parent_job_id")]
        stuck = []
        for job in jobs:
            if job["status"] != "running":
                continue
            started = _timestamp(job.get("started_at"))
            if started is None:
                continue
            age = (now - started).total_seconds()
            if age >= DEFAULT_THRESHOLDS["stuck_seconds"]:
                stuck.append({
                    "job_id": job["job_id"],
                    "stage": job["current_stage"],
                    "age_seconds": round(age, 3),
                    "correlation_id": job["correlation_id"],
                })

        draft_rows = []
        for row in observations:
            if row["metric"] != "first_draft_seconds" or str(row.get("quality") or "").casefold() != "text":
                continue
            source_pages = _page_count(row.get("source_pages"))
            baseline_pages = _page_count(row.get("baseline_pages"))
            if (source_pages is not None and baseline_pages is not None
                    and source_pages <= 30 and baseline_pages <= 150):
                draft_rows.append({**row, "source_pages": source_pages, "baseline_pages": baseline_pages})
        draft_values = [float(row["assisted_seconds"]) for row in draft_rows if _safe_number(row["assisted_seconds"])]
        scan_counts = {"text": 0, "scan": 0, "other": 0}
        for row in observations:
            if row["metric"] == "first_draft_seconds":
                quality = str(row.get("quality") or "other").casefold()
                scan_counts[quality if quality in {"text", "scan"} else "other"] += 1

        retry_observations = [row for row in observations if row["metric"] == "retry_rate"]
        manual_observations = [row for row in observations if row["metric"] == "manual_review_rate"]
        retry_rate = _rate_percent(len(retried), len(jobs))
        manual_numerator = len([job for job in terminal if job["status"] == "blocked" or job["next_action"] == "manual_review"])
        manual_rate = _rate_percent(manual_numerator, len(terminal))
        retry_numerator, retry_denominator = len(retried), len(jobs)
        manual_denominator = len(terminal)
        if retry_observations:
            retry_rate = _observation_rate(retry_observations)
            retry_numerator = sum(int(row["numerator"] or 0) for row in retry_observations)
            retry_denominator = sum(int(row["denominator"] or 0) for row in retry_observations)
        if manual_observations:
            manual_rate = _observation_rate(manual_observations)
            manual_numerator = sum(int(row["numerator"] or 0) for row in manual_observations)
            manual_denominator = sum(int(row["denominator"] or 0) for row in manual_observations)

        job_by_id = {job["job_id"]: job for job in jobs}
        job_measurements = [lifecycle_measurements(job) for job in jobs]
        stage_measurements = [lifecycle_measurements(job_by_id[stage["job_id"]], stage)
                              for stage in stages if stage["job_id"] in job_by_id]
        queue_delays = [item["queue_delay_ms"] for item in job_measurements if item["queue_delay_ms"] is not None]
        job_durations = [item["job_duration_ms"] for item in job_measurements if item["job_duration_ms"] is not None]
        stage_durations = [item["stage_duration_ms"] for item in stage_measurements if item["stage_duration_ms"] is not None]
        correlation_id = next((job["correlation_id"] for job in reversed(jobs) if _SAFE_KEY.fullmatch(job["correlation_id"] or "")), "monitoring")
        return {
            "workspace_key": current.workspace_key,
            "jobs": {"total": len(jobs), "terminal": len(terminal), "completed": len([job for job in terminal if job["status"] == "completed"]),
                      "failed": len(failed), "blocked": len([job for job in terminal if job["status"] == "blocked"]),
                      "failure_rate_percent": _rate_percent(len(failed), len(terminal)),
                      "failure_rate": {"numerator": len(failed), "denominator": len(terminal),
                                       "percent": _rate_percent(len(failed), len(terminal))},
                      "retry_rate_percent": retry_rate,
                      "retry_rate": {"numerator": retry_numerator, "denominator": retry_denominator, "percent": retry_rate},
                      "manual_review_rate_percent": manual_rate,
                      "manual_review_rate": {"numerator": manual_numerator, "denominator": manual_denominator, "percent": manual_rate},
                      "stuck": stuck},
            "lifecycle": {"stages": len(stages), "stage_samples": len(stage_durations),
                          "queue_delay_samples": len(queue_delays), "job_duration_samples": len(job_durations),
                          "stage_duration_samples": len(stage_durations),
                          "queue_delay_p50_ms": _percentile(queue_delays, 0.50),
                          "queue_delay_p95_ms": _percentile(queue_delays, 0.95),
                          "job_duration_p50_ms": _percentile(job_durations, 0.50),
                          "job_duration_p95_ms": _percentile(job_durations, 0.95),
                          "stage_duration_p50_ms": _percentile(stage_durations, 0.50),
                          "stage_duration_p95_ms": _percentile(stage_durations, 0.95),
                          "correlation_id": correlation_id},
            "draft_performance": {
                "available": len(draft_values) >= MIN_COHORT,
                "cohort_size": len(draft_values),
                "p50_seconds": _percentile(draft_values, 0.50) if len(draft_values) >= MIN_COHORT else None,
                "p95_seconds": _percentile(draft_values, 0.95) if len(draft_values) >= MIN_COHORT else None,
                "page_count_p50": median([int(row["source_pages"]) for row in draft_rows]) if len(draft_rows) >= MIN_COHORT else None,
                "scan_status": scan_counts,
                "target_seconds": DEFAULT_THRESHOLDS["draft_p95_seconds"],
                "target_status": "measured" if len(draft_values) >= MIN_COHORT else "unavailable",
            },
        }

    def evaluate(self, metrics, thresholds=None):
        thresholds = validate_thresholds(thresholds)
        jobs = metrics["jobs"]
        correlation_id = metrics["lifecycle"]["correlation_id"]
        candidates = []
        if jobs["failure_rate_percent"] is not None and jobs["failure_rate_percent"] >= thresholds["failure_rate_percent"]:
            candidates.append(("warning", "worker", "failure_rate_percent", jobs["failure_rate_percent"], thresholds["failure_rate_percent"], correlation_id))
        if jobs["retry_rate_percent"] is not None and jobs["retry_rate_percent"] >= thresholds["retry_rate_percent"]:
            candidates.append(("warning", "queue", "retry_rate_percent", jobs["retry_rate_percent"], thresholds["retry_rate_percent"], correlation_id))
        p95 = metrics["draft_performance"]["p95_seconds"]
        if p95 is not None and p95 >= thresholds["draft_p95_seconds"]:
            candidates.append(("warning", "draft-performance", "draft_p95_seconds", p95, thresholds["draft_p95_seconds"], correlation_id))
        for stuck in jobs["stuck"]:
            critical = stuck["age_seconds"] >= thresholds["stuck_seconds"] * 2
            candidates.append(("critical" if critical else "warning",
                               "worker", "stuck_job_age_seconds", stuck["age_seconds"],
                               thresholds["stuck_seconds"] * (2 if critical else 1), stuck["correlation_id"]))
        alerts = []
        for severity, component, metric, observed, threshold, correlation in candidates:
            alert_key = "alert_" + sha256(f"{component}|{metric}|{threshold}|{correlation}".encode("utf-8")).hexdigest()[:32]
            alerts.append({"alert_key": alert_key, "severity": severity, "component": component, "metric": metric,
                           "observed_value": round(float(observed), 3), "threshold": round(float(threshold), 3),
                           "runbook_ref": RUNBOOK_REF, "correlation_id": correlation})
        return alerts

    def _record_alerts(self, alerts):
        now = self.clock()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        stamp = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        with closing(self.store.connect()) as db, db:
            for alert in alerts:
                if (not _SAFE_KEY.fullmatch(alert["alert_key"]) or not _SAFE_KEY.fullmatch(alert["component"])
                        or not _SAFE_KEY.fullmatch(alert["metric"]) or not _SAFE_KEY.fullmatch(alert["correlation_id"])
                        or not _SAFE_REF.fullmatch(alert["runbook_ref"])):
                    raise MonitoringError("The processing alert contains an unsafe identifier.")
                db.execute(
                    "INSERT OR IGNORE INTO processing_alert "
                    "(workspace_key,alert_key,severity,component,metric,observed_value,threshold,runbook_ref,correlation_id,first_seen_at,last_seen_at,occurrences) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",
                    (self.store.workspace_key, alert["alert_key"], alert["severity"], alert["component"], alert["metric"],
                     alert["observed_value"], alert["threshold"], alert["runbook_ref"], alert["correlation_id"], stamp, stamp),
                )
                db.execute(
                    "UPDATE processing_alert SET severity=?, observed_value=?, threshold=?, correlation_id=?, last_seen_at=?, occurrences=occurrences+1 "
                    "WHERE workspace_key=? AND alert_key=? AND last_seen_at <> ?",
                    (alert["severity"], alert["observed_value"], alert["threshold"], alert["correlation_id"], stamp,
                     self.store.workspace_key, alert["alert_key"], stamp),
                )

    def alerts(self, context=None):
        require_context(context, self.store)
        with closing(self.store.connect()) as db:
            return [dict(row) for row in db.execute(
                "SELECT alert_key,severity,component,metric,observed_value,threshold,runbook_ref,correlation_id,first_seen_at,last_seen_at,occurrences "
                "FROM processing_alert WHERE workspace_key=? ORDER BY last_seen_at DESC, alert_key",
                (self.store.workspace_key,),
            )]

    def scorecard(self, context=None):
        current = require_context(context, self.store)
        metrics = self.metrics(context=current)
        alerts = self.evaluate(metrics)
        self._record_alerts(alerts)
        history = self.alerts(context=current)
        active_keys = {alert["alert_key"] for alert in alerts}
        for alert in history:
            alert["active"] = alert["alert_key"] in active_keys
        return {"metrics": metrics, "alerts": history, "thresholds": dict(DEFAULT_THRESHOLDS),
                "alerts_available": True}


def _rate_percent(numerator, denominator):
    return round(numerator / denominator * 100, 3) if denominator else None


def _page_count(value):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _observation_rate(rows):
    numerator = sum(int(row["numerator"] or 0) for row in rows)
    denominator = sum(int(row["denominator"] or 0) for row in rows)
    return _rate_percent(numerator, denominator)
