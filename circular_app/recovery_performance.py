"""Fail-closed recovery and pilot-performance acceptance evidence.

This module is a bounded projection over the existing recovery-drill and
processing-monitoring boundaries.  It records only safe measurements and
target comparisons; it does not run recovery, readiness, worker, or approval
policy and it never authorizes production access.
"""

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
import re

from .authorization import require_context
from .monitoring import ProcessingMonitor
from .sources import IntakeError


FORMAT = "rbi-recovery-performance-acceptance-v1"
EVIDENCE_SOURCES = frozenset({"deterministic_local", "staging_provider"})
MIN_COHORT = 2
TARGETS = {
    "rpo_seconds": 86_400.0,
    "rto_seconds": 14_400.0,
    "draft_p95_seconds": 300.0,
    "failure_rate_percent": 10.0,
    "retry_rate_percent": 20.0,
}
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
HEX64 = re.compile(r"[a-f0-9]{64}\Z")
TEXT_MARKERS = ("body_text", "source_text", "document", "excerpt", "prompt", "credential", "password", "token", "request_body", "provider_response")


class RecoveryPerformanceError(IntakeError):
    """Acceptance evidence is missing, unsafe, or internally inconsistent."""

    def __init__(self, message, code="recovery_performance_invalid"):
        self.code = code
        super().__init__(message, code)


def _safe_code(value, field, optional=False):
    if optional and value in (None, ""):
        return None
    if not isinstance(value, str) or not CODE.fullmatch(value):
        raise RecoveryPerformanceError(f"The acceptance {field} is invalid.")
    return value


def _safe_text(value, field, maximum=512, optional=False):
    if optional and value in (None, ""):
        return None
    if (not isinstance(value, str) or not value or len(value) > maximum
            or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value)
            or any(marker in value.casefold() for marker in TEXT_MARKERS)):
        raise RecoveryPerformanceError(f"The acceptance {field} is invalid.")
    return value


def _number(value, field, maximum=31_536_000, optional=False):
    if optional and value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise RecoveryPerformanceError(f"The acceptance {field} is invalid.") from exc
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(numeric) or numeric < 0 or numeric > maximum):
        raise RecoveryPerformanceError(f"The acceptance {field} is invalid.")
    return numeric


def _count(value, field, optional=False):
    if optional and value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 2**31 - 1:
        raise RecoveryPerformanceError(f"The acceptance {field} is invalid.")
    return value


def _timestamp(value, field="timestamp"):
    if not isinstance(value, str) or len(value) > 64:
        raise RecoveryPerformanceError(f"The acceptance {field} is invalid.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise RecoveryPerformanceError(f"The acceptance {field} is invalid.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _validated_provider_evidence(value):
    if not isinstance(value, dict) or set(value) != {"validated", "evidence_id", "operator_ref", "issued_at", "signature"}:
        raise RecoveryPerformanceError("Provider evidence envelope is invalid.", "provider_evidence_invalid")
    if value.get("validated") is not True:
        raise RecoveryPerformanceError("Provider evidence is not validated.", "provider_evidence_unvalidated")
    evidence_id = _safe_code(value.get("evidence_id"), "provider evidence identifier")
    operator_ref = _safe_text(value.get("operator_ref"), "provider operator reference")
    issued_at = _timestamp(value.get("issued_at"), "provider issued time")
    if not isinstance(value.get("signature"), str) or not HEX64.fullmatch(value["signature"]):
        raise RecoveryPerformanceError("Provider evidence signature is invalid.", "provider_evidence_invalid")
    return {"validated": True, "evidence_id": evidence_id, "operator_ref": operator_ref,
            "issued_at": issued_at, "signature": value["signature"]}


def _percent(numerator, denominator):
    return round(numerator / denominator * 100, 3) if denominator else None


def _rate(value, field):
    if value is None:
        return {"numerator": 0, "denominator": 0, "percent": None}
    if not isinstance(value, dict) or set(value) - {"numerator", "denominator", "percent"}:
        raise RecoveryPerformanceError(f"The acceptance {field} metric is invalid.")
    numerator = _count(value.get("numerator"), f"{field} numerator")
    denominator = _count(value.get("denominator"), f"{field} denominator")
    if denominator == 0 and numerator != 0:
        raise RecoveryPerformanceError(f"The acceptance {field} metric is invalid.")
    if numerator > denominator:
        raise RecoveryPerformanceError(f"The acceptance {field} metric is invalid.")
    expected = _percent(numerator, denominator)
    if value.get("percent") is not None:
        supplied = value["percent"]
        if (isinstance(supplied, bool) or not isinstance(supplied, (int, float))
                or not math.isfinite(float(supplied)) or round(float(supplied), 3) != expected):
            raise RecoveryPerformanceError(f"The acceptance {field} metric is inconsistent.")
    return {"numerator": numerator, "denominator": denominator, "percent": expected}


def validate_recovery_evidence(value, workspace_key=None):
    """Normalize measured recovery evidence without accepting sensitive data."""
    if not isinstance(value, dict):
        raise RecoveryPerformanceError("Recovery evidence must be an object.")
    allowed = {"drill_id", "workspace_key", "backup_id", "evidence_source", "provider_evidence", "status", "failure_injection", "rpo_seconds", "rto_seconds",
               "integrity", "readiness_status", "readiness_code", "operator_action", "failure_code", "owner",
               "remediation", "correlation_id", "measured_at"}
    if set(value) - allowed:
        raise RecoveryPerformanceError("Recovery evidence contains unsupported fields.")
    if workspace_key is not None and value.get("workspace_key") not in (None, workspace_key):
        raise RecoveryPerformanceError("Recovery evidence workspace scope does not match.", "scope_denied")
    source = value.get("evidence_source")
    if source not in EVIDENCE_SOURCES:
        raise RecoveryPerformanceError("Recovery evidence source must be labelled.", "evidence_unlabelled")
    provider_evidence = _validated_provider_evidence(value.get("provider_evidence")) if source == "staging_provider" else None
    if source == "deterministic_local" and value.get("provider_evidence") is not None:
        raise RecoveryPerformanceError("Local recovery evidence cannot include provider metadata.", "evidence_mode_mismatch")
    status = value.get("status")
    if status not in {"succeeded", "failed", "incomplete"}:
        raise RecoveryPerformanceError("Recovery evidence status is invalid.")
    failure_injection = value.get("failure_injection")
    if failure_injection not in {"passed", "failed", "not_run"}:
        raise RecoveryPerformanceError("Recovery failure-injection status is invalid.")
    readiness = value.get("readiness_status")
    if readiness not in {"ready", "not_ready", "unavailable"}:
        raise RecoveryPerformanceError("Recovery readiness status is invalid.")
    normalized = {
        "drill_id": _count(value.get("drill_id"), "drill identifier", optional=True),
        "workspace_key": workspace_key or value.get("workspace_key"),
        "backup_id": _safe_code(value.get("backup_id"), "backup identifier"),
        "evidence_source": source,
        "status": status,
        "failure_injection": failure_injection,
        "rpo_seconds": _number(value.get("rpo_seconds"), "RPO", optional=True),
        "rto_seconds": _number(value.get("rto_seconds"), "RTO", optional=True),
        "integrity": value.get("integrity"),
        "readiness_status": readiness,
        "readiness_code": _safe_code(value.get("readiness_code"), "readiness code", optional=True),
        "operator_action": _safe_code(value.get("operator_action"), "operator action"),
        "failure_code": _safe_code(value.get("failure_code"), "failure code", optional=True),
        "owner": _safe_text(value.get("owner", "Operations owner"), "owner"),
        "remediation": _safe_text(value.get("remediation", "Review the recovery evidence and rerun the drill."), "remediation"),
        "correlation_id": _safe_code(value.get("correlation_id"), "correlation identifier"),
        "measured_at": _timestamp(value.get("measured_at")),
    }
    if provider_evidence is not None:
        normalized["provider_evidence"] = provider_evidence
    if not isinstance(normalized["integrity"], bool):
        raise RecoveryPerformanceError("Recovery integrity must be a boolean.")
    if status == "succeeded" and normalized["failure_code"] is not None:
        raise RecoveryPerformanceError("Successful recovery evidence cannot have a failure code.")
    if status != "succeeded" and not normalized["failure_code"]:
        raise RecoveryPerformanceError("Failed or incomplete recovery evidence needs a safe failure code.")
    if status != "succeeded" and readiness == "ready":
        raise RecoveryPerformanceError("Failed or incomplete recovery evidence cannot be ready.")
    return normalized


def validate_performance_evidence(value, workspace_key=None):
    """Normalize performance measurements with cohort and rate context."""
    if not isinstance(value, dict):
        raise RecoveryPerformanceError("Performance evidence must be an object.")
    allowed = {"workspace_key", "evidence_source", "provider_evidence", "draft_time", "queue_delay", "errors", "retries",
               "manual_review", "scan_status", "correlation_id", "owner", "remediation", "measured_at"}
    if set(value) - allowed:
        raise RecoveryPerformanceError("Performance evidence contains unsupported fields.")
    if workspace_key is not None and value.get("workspace_key") not in (None, workspace_key):
        raise RecoveryPerformanceError("Performance evidence workspace scope does not match.", "scope_denied")
    source = value.get("evidence_source")
    if source not in EVIDENCE_SOURCES:
        raise RecoveryPerformanceError("Performance evidence source must be labelled.", "evidence_unlabelled")
    provider_evidence = _validated_provider_evidence(value.get("provider_evidence")) if source == "staging_provider" else None
    if source == "deterministic_local" and value.get("provider_evidence") is not None:
        raise RecoveryPerformanceError("Local performance evidence cannot include provider metadata.", "evidence_mode_mismatch")
    draft = value.get("draft_time")
    if not isinstance(draft, dict) or set(draft) - {"p50_seconds", "p95_seconds", "cohort_size", "target_status"}:
        raise RecoveryPerformanceError("Draft performance evidence is invalid.")
    cohort = _count(draft.get("cohort_size"), "draft cohort size")
    p50 = _number(draft.get("p50_seconds"), "draft p50", optional=True)
    p95 = _number(draft.get("p95_seconds"), "draft p95", optional=True)
    if p50 is not None and p95 is not None and p50 > p95:
        raise RecoveryPerformanceError("Draft percentile measurements are inconsistent.")
    if cohort >= MIN_COHORT and (p50 is None or p95 is None):
        raise RecoveryPerformanceError("A representative draft cohort needs p50 and p95 measurements.")
    if cohort < MIN_COHORT and (p50 is not None or p95 is not None):
        raise RecoveryPerformanceError("Undersized draft cohorts cannot claim percentile measurements.")
    target_status = draft.get("target_status", "measured" if cohort >= MIN_COHORT else "unavailable")
    if target_status not in {"measured", "unavailable"}:
        raise RecoveryPerformanceError("Draft target status is invalid.")
    rates = {name: _rate(value.get(name), name) for name in ("errors", "retries", "manual_review")}
    scan_status = value.get("scan_status")
    if scan_status is None:
        raise RecoveryPerformanceError("Performance scan status is unavailable.")
    if (not isinstance(scan_status, dict) or set(scan_status) - {"text", "scan", "other"}
            or any(not isinstance(item, int) or isinstance(item, bool) or item < 0 for item in scan_status.values())):
        raise RecoveryPerformanceError("Performance scan status is invalid.")
    normalized = {
        "workspace_key": workspace_key or value.get("workspace_key"),
        "evidence_source": source,
        "draft_time": {"p50_seconds": p50, "p95_seconds": p95, "cohort_size": cohort, "target_status": target_status},
        "queue_delay": _measurement(value.get("queue_delay"), "queue delay", unit="ms"),
        "errors": rates["errors"], "retries": rates["retries"], "manual_review": rates["manual_review"],
        "scan_status": {key: scan_status.get(key, 0) for key in ("text", "scan", "other")},
        "correlation_id": _safe_code(value.get("correlation_id"), "correlation identifier"),
        "owner": _safe_text(value.get("owner", "Operations owner"), "owner"),
        "remediation": _safe_text(value.get("remediation", "Review processing health and collect representative evidence."), "remediation"),
        "measured_at": _timestamp(value.get("measured_at")),
    }
    if provider_evidence is not None:
        normalized["provider_evidence"] = provider_evidence
    return normalized


def _measurement(value, field, unit):
    if value is None:
        return {"p50_" + unit: None, "p95_" + unit: None, "sample_size": 0, "status": "unavailable"}
    if not isinstance(value, dict) or set(value) - {"p50_" + unit, "p95_" + unit, "sample_size", "status"}:
        raise RecoveryPerformanceError(f"The acceptance {field} metric is invalid.")
    sample = _count(value.get("sample_size"), f"{field} sample size")
    p50 = _number(value.get("p50_" + unit), f"{field} p50", maximum=31_536_000, optional=True)
    p95 = _number(value.get("p95_" + unit), f"{field} p95", maximum=31_536_000, optional=True)
    if p50 is not None and p95 is not None and p50 > p95:
        raise RecoveryPerformanceError(f"The acceptance {field} percentiles are inconsistent.")
    if sample >= MIN_COHORT and (p50 is None or p95 is None):
        raise RecoveryPerformanceError(f"A representative {field} cohort needs p50 and p95 measurements.")
    return {"p50_" + unit: p50, "p95_" + unit: p95, "sample_size": sample,
            "status": "measured" if sample >= MIN_COHORT else "unavailable"}


def _metric_status(observed, target):
    if observed is None:
        return "incomplete"
    return "pass" if observed <= target else "fail"


def _comparison(recovery, performance):
    checks = []
    for name, evidence in (("rpo_seconds", recovery), ("rto_seconds", recovery)):
        checks.append({"metric": name, "observed": evidence[name], "target": TARGETS[name],
                       "status": _metric_status(evidence[name], TARGETS[name]),
                       "evidence_source": evidence["evidence_source"], "correlation_id": evidence["correlation_id"],
                       "owner": evidence["owner"], "remediation": evidence["remediation"]})
    draft = performance["draft_time"]
    checks.append({"metric": "draft_p95_seconds", "observed": draft["p95_seconds"], "target": TARGETS["draft_p95_seconds"],
                   "status": _metric_status(draft["p95_seconds"], TARGETS["draft_p95_seconds"]),
                   "evidence_source": performance["evidence_source"], "correlation_id": performance["correlation_id"],
                   "owner": performance["owner"], "remediation": performance["remediation"]})
    for name, evidence in (("failure_rate_percent", performance["errors"]), ("retry_rate_percent", performance["retries"])):
        checks.append({"metric": name, "observed": evidence["percent"], "target": TARGETS[name],
                       "status": _metric_status(evidence["percent"], TARGETS[name]),
                       "evidence_source": performance["evidence_source"], "correlation_id": performance["correlation_id"],
                       "owner": performance["owner"], "remediation": performance["remediation"]})
    queue_status = "report_only" if performance["queue_delay"]["status"] == "measured" else "incomplete"
    manual_status = "report_only" if performance["manual_review"]["denominator"] else "incomplete"
    checks.extend([
        {"metric": "queue_delay", "observed": performance["queue_delay"], "target": None, "status": queue_status,
         "evidence_source": performance["evidence_source"], "correlation_id": performance["correlation_id"],
         "owner": performance["owner"], "remediation": performance["remediation"]},
        {"metric": "manual_review_rate", "observed": performance["manual_review"], "target": None, "status": manual_status,
         "evidence_source": performance["evidence_source"], "correlation_id": performance["correlation_id"],
         "owner": performance["owner"], "remediation": performance["remediation"]},
    ])
    blockers = []
    if recovery["status"] != "succeeded":
        blockers.append({"code": recovery["failure_code"], "metric": "recovery_status", "owner": recovery["owner"], "remediation": recovery["remediation"], "correlation_id": recovery["correlation_id"]})
    if not recovery["integrity"]:
        blockers.append({"code": "recovery_integrity_failed", "metric": "integrity", "owner": recovery["owner"], "remediation": recovery["remediation"], "correlation_id": recovery["correlation_id"]})
    if recovery["readiness_status"] == "not_ready":
        blockers.append({"code": recovery["readiness_code"] or "readiness_failed", "metric": "readiness", "owner": recovery["owner"], "remediation": recovery["remediation"], "correlation_id": recovery["correlation_id"]})
    elif recovery["readiness_status"] == "unavailable":
        blockers.append({"code": "readiness_unavailable", "metric": "readiness", "owner": recovery["owner"], "remediation": recovery["remediation"], "correlation_id": recovery["correlation_id"]})
    if recovery["failure_injection"] != "passed":
        blockers.append({"code": "failure_injection_failed" if recovery["failure_injection"] == "failed" else "failure_injection_incomplete",
                         "metric": "failure_injection", "owner": recovery["owner"],
                         "remediation": recovery["remediation"], "correlation_id": recovery["correlation_id"]})
    for check in checks:
        if check["status"] == "fail":
            blockers.append({"code": "target_missed", "metric": check["metric"], "owner": check["owner"], "remediation": check["remediation"], "correlation_id": check["correlation_id"]})
        elif check["status"] == "incomplete":
            blockers.append({"code": "evidence_incomplete", "metric": check["metric"], "owner": check["owner"], "remediation": check["remediation"], "correlation_id": check["correlation_id"]})
    status = "blocked" if any(item["code"] != "evidence_incomplete" for item in blockers) else "incomplete" if blockers else "ready"
    return {"status": status, "targets": dict(TARGETS), "checks": checks, "blockers": blockers}


def local_performance_evidence(metrics):
    """Turn the existing content-safe monitor output into labelled evidence."""
    jobs = metrics["jobs"]
    lifecycle = metrics["lifecycle"]
    draft = metrics["draft_performance"]
    return validate_performance_evidence({
        "evidence_source": "deterministic_local",
        "draft_time": {"p50_seconds": draft["p50_seconds"], "p95_seconds": draft["p95_seconds"],
                        "cohort_size": draft["cohort_size"], "target_status": draft["target_status"]},
        "queue_delay": {"p50_ms": lifecycle["queue_delay_p50_ms"], "p95_ms": lifecycle["queue_delay_p95_ms"],
                        "sample_size": lifecycle.get("queue_delay_samples", 0)},
        "errors": jobs.get("failure_rate", {"numerator": 0, "denominator": 0, "percent": None}),
        "retries": jobs.get("retry_rate", {"numerator": 0, "denominator": 0, "percent": None}),
        "manual_review": jobs.get("manual_review_rate", {"numerator": 0, "denominator": 0, "percent": None}),
        "scan_status": draft["scan_status"], "correlation_id": lifecycle["correlation_id"],
        "owner": "Operations owner", "remediation": "Review processing health and collect representative evidence.",
        "measured_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    })


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class RecoveryPerformanceService:
    """Immutable workspace-scoped recovery/performance gate evidence."""

    def __init__(self, store):
        self.store = store
        self.workspace_key = store.workspace_key

    def _read_context(self, context):
        return require_context(context, self.store, roles={"analyst", "compliance", "product", "audit"})

    def _write_context(self, context):
        return require_context(context, self.store, roles={"compliance", "product"})

    def _latest_recovery(self):
        with closing(self.store.connect()) as db:
            row = db.execute("SELECT * FROM recovery_drill WHERE workspace_key=? ORDER BY id DESC LIMIT 1", (self.workspace_key,)).fetchone()
        if not row:
            return None
        return {
            "drill_id": row["id"], "workspace_key": self.workspace_key, "backup_id": row["backup_id"],
            "evidence_source": "deterministic_local", "status": row["status"],
            "failure_injection": "not_run",
            "rpo_seconds": row["rpo_seconds"], "rto_seconds": row["rto_seconds"], "integrity": bool(row["integrity"]),
            "readiness_status": "unavailable", "readiness_code": None, "operator_action": row["operator_action"],
            "failure_code": row["failure_code"], "owner": "Operations owner",
            "remediation": "Record a readiness probe result and rerun the recovery gate.", "correlation_id": f"recovery-{row['id']}",
            "measured_at": row["completed_at"] or row["started_at"],
        }

    def run(self, recovery=None, performance=None, actor="compliance", context=None, request_id=None, acceptance_id=None):
        current = self._write_context(context)
        recovery = validate_recovery_evidence(
            self._latest_recovery() if recovery is None else recovery, self.workspace_key,
        )
        if performance is None:
            performance = local_performance_evidence(ProcessingMonitor(self.store).metrics(context=current))
        else:
            performance = validate_performance_evidence(performance, self.workspace_key)
        comparison = _comparison(recovery, performance)
        payload = {"format": FORMAT, "recovery": recovery, "performance": performance, "comparison": comparison}
        fingerprint = hashlib.sha256(_canonical(payload).encode()).hexdigest()
        acceptance_id = acceptance_id or "rpa_" + fingerprint[:32]
        if not re.fullmatch(r"rpa_[a-f0-9]{32}", acceptance_id):
            raise RecoveryPerformanceError("The acceptance identifier is invalid.")
        request_id = request_id if isinstance(request_id, str) and CODE.fullmatch(request_id) else fingerprint[:32]
        with closing(self.store.connect()) as db, db:
            existing = db.execute("SELECT * FROM recovery_performance_acceptance WHERE workspace_key=? AND acceptance_id=?", (self.workspace_key, acceptance_id)).fetchone()
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise RecoveryPerformanceError("The acceptance identifier is already bound to different evidence.", "acceptance_conflict")
                return self._row_result(existing, reused=True)
            insert_sql = """INSERT INTO recovery_performance_acceptance
                   (acceptance_id, workspace_key, recovery_source, performance_source, status, recovery, performance,
                    comparison, owner, remediation, correlation_id, fingerprint, actor_ref, request_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
            if getattr(self.store, "dialect", "sqlite") == "postgres":
                insert_sql += " ON CONFLICT (workspace_key, acceptance_id) DO NOTHING"
            else:
                insert_sql = insert_sql.replace("INSERT INTO", "INSERT OR IGNORE INTO", 1)
            db.execute(
                insert_sql,
                (acceptance_id, self.workspace_key, recovery["evidence_source"], performance["evidence_source"], comparison["status"],
                 _canonical(recovery), _canonical(performance), _canonical(comparison),
                 recovery["owner"], recovery["remediation"], recovery["correlation_id"], fingerprint,
                 current.identity_ref, request_id),
            )
            row = db.execute("SELECT * FROM recovery_performance_acceptance WHERE workspace_key=? AND acceptance_id=?", (self.workspace_key, acceptance_id)).fetchone()
        return self._row_result(row, reused=False)

    def _row_result(self, row, reused=False):
        return {"format": FORMAT, "acceptance_id": row["acceptance_id"], "workspace_key": row["workspace_key"],
                "status": row["status"], "evidence_source": {"recovery": row["recovery_source"], "performance": row["performance_source"]},
                "recovery": json.loads(row["recovery"]), "performance": json.loads(row["performance"]),
                "comparison": json.loads(row["comparison"]), "owner": row["owner"], "remediation": row["remediation"],
                "correlation_id": row["correlation_id"], "created_at": row["created_at"], "reused": reused}

    def checklist(self, acceptance_id=None, context=None):
        self._read_context(context)
        with closing(self.store.connect()) as db:
            if acceptance_id is None:
                row = db.execute("SELECT * FROM recovery_performance_acceptance WHERE workspace_key=? ORDER BY created_at DESC, id DESC LIMIT 1", (self.workspace_key,)).fetchone()
            else:
                row = db.execute("SELECT * FROM recovery_performance_acceptance WHERE workspace_key=? AND acceptance_id=?", (self.workspace_key, acceptance_id)).fetchone()
        if not row:
            return {"status": "incomplete", "acceptance": None, "blockers": [{"code": "acceptance_unavailable", "owner": "Operations owner", "remediation": "Record recovery and performance evidence before pilot release.", "correlation_id": "recovery-performance"}]}
        try:
            result = self._row_result(row)
            recovery = validate_recovery_evidence(result["recovery"], self.workspace_key)
            performance = validate_performance_evidence(result["performance"], self.workspace_key)
            comparison = _comparison(recovery, performance)
            expected = {"format": FORMAT, "recovery": recovery, "performance": performance, "comparison": comparison}
            fingerprint = hashlib.sha256(_canonical(expected).encode()).hexdigest()
            if (row["fingerprint"] != fingerprint or row["status"] != comparison["status"]
                    or row["owner"] != recovery["owner"] or row["remediation"] != recovery["remediation"]
                    or row["correlation_id"] != recovery["correlation_id"]
                    or row["recovery_source"] != recovery["evidence_source"]
                    or row["performance_source"] != performance["evidence_source"]):
                raise RecoveryPerformanceError("The acceptance fingerprint is invalid.")
        except (KeyError, TypeError, ValueError, RecoveryPerformanceError):
            return {"status": "blocked", "acceptance": {"acceptance_id": row["acceptance_id"], "created_at": row["created_at"]},
                    "blockers": [{"code": "acceptance_malformed", "owner": row["owner"], "remediation": row["remediation"], "correlation_id": row["correlation_id"]}]}
        result["comparison"] = comparison
        result["status"] = comparison["status"]
        result["blockers"] = comparison["blockers"]
        return result

    def records(self, context=None):
        self._read_context(context)
        with closing(self.store.connect()) as db:
            rows = db.execute("SELECT acceptance_id, recovery_source, performance_source, status, owner, remediation, correlation_id, created_at FROM recovery_performance_acceptance WHERE workspace_key=? ORDER BY created_at DESC, id DESC", (self.workspace_key,)).fetchall()
        return [dict(row) for row in rows]


def validate_record(row, workspace_key):
    """Validate one transfer row and its immutable fingerprint."""
    if not isinstance(row, dict) or row.get("workspace_key") != workspace_key:
        raise RecoveryPerformanceError("The transfer acceptance workspace is invalid.")
    for key in ("recovery", "performance", "comparison"):
        if not isinstance(row.get(key), str) or len(row[key]) > 100000:
            raise RecoveryPerformanceError("The transfer acceptance payload is invalid.")
    try:
        recovery = validate_recovery_evidence(json.loads(row["recovery"]), workspace_key)
        performance = validate_performance_evidence(json.loads(row["performance"]), workspace_key)
        comparison = _comparison(recovery, performance)
    except (TypeError, ValueError, UnicodeError) as exc:
        raise RecoveryPerformanceError("The transfer acceptance payload is invalid.") from exc
    try:
        stored_comparison = json.loads(row["comparison"])
    except (TypeError, ValueError, UnicodeError) as exc:
        raise RecoveryPerformanceError("The transfer acceptance comparison is invalid.") from exc
    expected = {"format": FORMAT, "recovery": recovery, "performance": performance, "comparison": comparison}
    fingerprint = hashlib.sha256(_canonical(expected).encode()).hexdigest()
    if (stored_comparison != comparison or row.get("fingerprint") != fingerprint
            or row.get("status") != comparison["status"]
            or row.get("owner") != recovery["owner"] or row.get("remediation") != recovery["remediation"]
            or row.get("correlation_id") != recovery["correlation_id"]):
        raise RecoveryPerformanceError("The transfer acceptance fingerprint is invalid.")
    if row.get("recovery_source") != recovery["evidence_source"] or row.get("performance_source") != performance["evidence_source"]:
        raise RecoveryPerformanceError("The transfer acceptance evidence source is invalid.")
    return expected
