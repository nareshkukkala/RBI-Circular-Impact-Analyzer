"""Safe, content-preserving export/import between SQLite and relational stores."""

import base64
from contextlib import closing
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile

from . import CURRENT_SCHEMA_VERSION, REQUIRED_TABLES, MigrationError, apply_migrations, schema_ready
from ..artifacts import ArtifactScope, LocalArtifactStore, artifact_key


TRANSFER_TABLES = (
    "source", "supplied_source_link", "workspace_identity", "assessment_revision",
    "catalog_revision", "pilot_observation", "artifact", "retention_run", "retention_event", "recovery_drill",
    "workspace_membership", "membership_audit", "durable_job", "durable_job_stage", "durable_job_audit", "durable_job_retry", "processing_alert",
    "jira_integration_revision", "jira_integration_audit",
    "jira_mapping_revision", "jira_preview_snapshot",
    "jira_creation_intent", "jira_dispatch_attempt", "jira_dispatch_outcome", "jira_dispatch_audit",
    "jira_reconciliation_evidence", "jira_reconciliation_decision",
    "scenario_manifest", "scenario_run", "security_acceptance_manifest", "security_acceptance_result",
    "recovery_performance_acceptance", "pilot_release_decision", "pilot_release_attestation", "pilot_release_exception",
)
TRANSFER_COLUMNS = {
    "source": ("id", "workspace_key", "publisher", "source_url", "final_url", "version", "content_type", "digest", "raw", "title", "reference", "publication_date", "body_text", "parse_status", "parse_result_id", "parse_result_digest", "parser_version", "configuration_version", "blocker_code", "imported_at"),
    "supplied_source_link": ("source_id", "url"),
    "workspace_identity": ("singleton", "key"),
    "assessment_revision": ("assessment", "revision", "payload", "actor", "event", "created", "workspace_key", "idempotency_key", "validation_state", "blocker_code", "parser_version", "model_version", "template_version", "configuration_version", "job_id", "run_id", "parse_result_id", "anchor_digest"),
    "catalog_revision": ("kind", "id", "version", "workspace_key", "payload", "original", "actor", "created"),
    "pilot_observation": ("id", "workspace_key", "benchmark", "segment", "issuer", "quality", "track", "metric", "blocker", "numerator", "denominator", "manual_seconds", "assisted_seconds", "source_pages", "baseline_pages", "actor", "recorded_at"),
    "artifact": ("id", "workspace_key", "artifact_type", "storage_key", "object_version", "digest", "size", "media_type", "provenance", "source_id", "assessment", "revision", "entity", "created_at", "object_bytes"),
    "retention_run": ("id", "workspace_key", "policy", "started_at", "completed_at", "status", "evaluated", "purged", "protected", "deferred", "retained"),
    "retention_event": ("id", "run_id", "workspace_key", "artifact_id", "action", "reason", "storage_key", "digest", "object_version", "created_at"),
    "recovery_drill": ("id", "workspace_key", "backup_id", "operator_action", "started_at", "completed_at", "status", "rpo_seconds", "rto_seconds", "integrity", "failure_code"),
    "workspace_membership": ("id", "workspace_key", "identity_ref", "issuer", "role", "grants", "active", "version", "previous_id", "created_at", "updated_at", "actor_ref", "reason"),
    "membership_audit": ("id", "workspace_key", "membership_id", "identity_ref", "issuer", "action", "actor_ref", "reason", "request_id", "created_at"),
    "durable_job": ("job_id", "workspace_key", "run_id", "parent_job_id", "idempotency_key", "request_fingerprint", "envelope", "entity", "stage", "source_id", "source_version", "source_digest", "parse_result_id", "assessment", "assessment_revision", "profile_snapshot", "baseline_snapshot", "parser_version", "model_version", "template_version", "configuration_version", "validation_state", "blocker_code", "status", "current_stage", "progress", "retry_count", "max_retries", "created_at", "queued_at", "started_at", "completed_at", "failure_code", "outcome_code", "next_action", "lease_owner", "lease_expires_at", "correlation_id"),
    "durable_job_stage": ("job_id", "stage", "run_id", "ordinal", "status", "progress", "attempts", "retry_count", "created_at", "started_at", "completed_at", "failure_code", "outcome_code", "result_revision", "lease_owner", "lease_expires_at", "idempotency_key"),
    "durable_job_audit": ("id", "workspace_key", "job_id", "run_id", "stage", "event", "idempotency_key", "progress", "code", "created_at"),
    "durable_job_retry": ("workspace_key", "request_key", "request_fingerprint", "prior_job_id", "result_job_id", "stage", "mode", "created_at"),
    "processing_alert": ("workspace_key", "alert_key", "severity", "component", "metric", "observed_value", "threshold", "runbook_ref", "correlation_id", "first_seen_at", "last_seen_at", "occurrences"),
    "jira_integration_revision": ("id", "workspace_key", "revision", "site", "project_key", "project_id", "issue_type", "issue_type_id", "secret_reference", "credential_version", "validation_state", "enabled", "validated_at", "diagnostics", "actor_ref", "created_at"),
    "jira_integration_audit": ("id", "workspace_key", "integration_revision_id", "action", "outcome", "code", "actor_ref", "request_id", "created_at"),
    "jira_mapping_revision": ("id", "workspace_key", "revision", "mapping", "required_fields", "source", "actor_ref", "request_id", "created_at"),
    "jira_preview_snapshot": ("id", "workspace_key", "snapshot_id", "target_revision", "mapping_revision", "assessment", "assessment_revision", "story_pins", "payload", "diagnostics", "eligible", "actor_ref", "request_id", "membership_version", "created_at"),
    "jira_creation_intent": ("id", "intent_id", "workspace_key", "snapshot_id", "target_revision", "site", "project_key", "project_id", "issue_type", "issue_type_id", "mapping_revision", "assessment", "assessment_revision", "story_id", "story_revision", "story_digest", "marker", "compliance_approval_revision", "product_approval_revision", "membership_version", "actor_ref", "created_at"),
    "jira_dispatch_attempt": ("id", "attempt_id", "intent_id", "workspace_key", "idempotency_key", "request_fingerprint", "request_id", "actor_ref", "attempt_number", "created_at"),
    "jira_dispatch_outcome": ("id", "attempt_id", "workspace_key", "status", "issue_key", "issue_url", "failure_code", "created_at"),
    "jira_dispatch_audit": ("id", "workspace_key", "intent_id", "attempt_id", "story_id", "event", "code", "request_id", "created_at"),
    "jira_reconciliation_evidence": ("id", "evidence_id", "workspace_key", "intent_id", "attempt_id", "status", "evidence_code", "issue_key", "issue_url", "actor_ref", "request_id", "created_at"),
    "jira_reconciliation_decision": ("id", "decision_id", "workspace_key", "intent_id", "attempt_id", "decision", "rationale", "actor_ref", "request_id", "created_at"),
    "scenario_manifest": ("id", "manifest_id", "workspace_key", "version", "digest", "manifest", "actor_ref", "request_id", "created_at"),
    "scenario_run": ("id", "run_id", "manifest_id", "manifest_version", "workspace_key", "scenario_id", "scenario_fingerprint", "assessment", "assessment_revision", "source_id", "status", "expected_outcome", "observed_outcome", "blocker_code", "trace", "actor_ref", "request_id", "created_at"),
    "security_acceptance_manifest": ("id", "manifest_id", "workspace_key", "version", "digest", "evidence_mode", "scope", "manifest", "actor_ref", "request_id", "created_at"),
    "security_acceptance_result": ("id", "result_id", "manifest_id", "manifest_version", "workspace_key", "test_id", "control_code", "category", "mandatory", "expected_outcome", "outcome", "evidence_source", "correlation_id", "actor_ref", "timestamp", "audit_code", "audit_recorded", "disclosed", "owner", "next_action", "result_fingerprint", "result", "created_at"),
    "recovery_performance_acceptance": ("id", "acceptance_id", "workspace_key", "recovery_source", "performance_source", "status", "recovery", "performance", "comparison", "owner", "remediation", "correlation_id", "fingerprint", "actor_ref", "request_id", "created_at"),
    "pilot_release_decision": ("id", "decision_id", "workspace_key", "revision", "state", "checklist_fingerprint", "checklist", "scope", "evidence_references", "risks", "rollback_criteria", "actor_ref", "actor_role", "reason", "environment", "external_write_stop", "recovery_evidence", "correlation_id", "request_id", "created_at"),
    "pilot_release_attestation": ("id", "attestation_id", "decision_id", "workspace_key", "role", "actor_ref", "rationale", "fingerprint", "correlation_id", "request_id", "created_at"),
    "pilot_release_exception": ("id", "exception_id", "decision_id", "workspace_key", "blocker_code", "owner_ref", "owner_role", "rationale", "compensating_control", "risk_treatment", "expires_at", "rollback_criteria", "correlation_id", "request_id", "created_at"),
}
DB_COLUMNS = {table: columns[:-1] if table == "artifact" else columns for table, columns in TRANSFER_COLUMNS.items()}
PRIMARY_KEYS = {
    "source": ("id",),
    "supplied_source_link": ("source_id", "url"),
    "workspace_identity": ("singleton",),
    "assessment_revision": ("assessment", "revision"),
    "catalog_revision": ("kind", "id", "version"),
    "pilot_observation": ("id",),
    "artifact": ("id",),
    "retention_run": ("id",),
    "retention_event": ("id",),
    "recovery_drill": ("id",),
    "workspace_membership": ("id",),
    "membership_audit": ("id",),
    "durable_job": ("job_id",),
    "durable_job_stage": ("job_id", "stage"),
    "durable_job_audit": ("id",),
    "durable_job_retry": ("workspace_key", "request_key"),
    "processing_alert": ("workspace_key", "alert_key"),
    "jira_integration_revision": ("id",),
    "jira_integration_audit": ("id",),
    "jira_mapping_revision": ("id",),
    "jira_preview_snapshot": ("id",),
    "jira_creation_intent": ("id",),
    "jira_dispatch_attempt": ("id",),
    "jira_dispatch_outcome": ("id",),
    "jira_dispatch_audit": ("id",),
    "jira_reconciliation_evidence": ("id",),
    "jira_reconciliation_decision": ("id",),
    "scenario_manifest": ("id",),
    "scenario_run": ("id",),
    "security_acceptance_manifest": ("id",),
    "security_acceptance_result": ("id",),
    "recovery_performance_acceptance": ("id",),
    "pilot_release_decision": ("id",),
    "pilot_release_attestation": ("id",),
    "pilot_release_exception": ("id",),
}
MEMBERSHIP_IDENTITY = re.compile(r"oidc:[0-9a-f]{32}\Z")
MEMBERSHIP_ROLES = frozenset({"analyst", "compliance", "product", "operations", "audit"})
MEMBERSHIP_ACTIONS = frozenset({"added", "updated", "deactivated", "reactivated", "legacy_bootstrap"})


def _valid_timestamp(value):
    if not isinstance(value, str) or not value or len(value) > 64:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    return True


def _valid_zoned_timestamp(value):
    if not _valid_timestamp(value):
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _backfill_legacy_ownership(tables, workspace_key):
    """Upgrade the supported pre-ownership row shape before strict validation."""
    for table in ("source", "catalog_revision", "pilot_observation"):
        current_columns = TRANSFER_COLUMNS[table]
        legacy_columns = tuple(column for column in current_columns if column != "workspace_key")
        normalized = []
        for row in tables[table]:
            if isinstance(row, dict) and tuple(row) == legacy_columns:
                normalized.append({
                    column: workspace_key if column == "workspace_key" else row[column]
                    for column in current_columns
                })
            else:
                normalized.append(row)
        tables[table] = normalized
    assessment_safety_fields = {
        "validation_state", "blocker_code", "parser_version", "model_version", "template_version",
        "configuration_version", "job_id", "run_id", "parse_result_id", "anchor_digest",
    }
    legacy_assessment = tuple(column for column in TRANSFER_COLUMNS["assessment_revision"]
                              if column != "idempotency_key" and column not in assessment_safety_fields)
    tables["assessment_revision"] = [
        {**row, "idempotency_key": None} if isinstance(row, dict) and tuple(row) == legacy_assessment else row
        for row in tables["assessment_revision"]
    ]
    legacy_assessment_v9 = tuple(column for column in TRANSFER_COLUMNS["assessment_revision"] if column not in assessment_safety_fields)
    tables["assessment_revision"] = [
        {**row, **{column: None for column in TRANSFER_COLUMNS["assessment_revision"] if column not in row}}
        if isinstance(row, dict) and tuple(row) == legacy_assessment_v9 else row
        for row in tables["assessment_revision"]
    ]
    legacy_source = tuple(column for column in TRANSFER_COLUMNS["source"] if column not in {
        "parse_result_id", "parse_result_digest", "parser_version", "configuration_version", "blocker_code",
    })
    tables["source"] = [
        {**row, **{column: None for column in TRANSFER_COLUMNS["source"] if column not in row}}
        if isinstance(row, dict) and tuple(row) == legacy_source else row
        for row in tables["source"]
    ]
    legacy_job_v6 = tuple(column for column in TRANSFER_COLUMNS["durable_job"] if column not in {"parent_job_id", "request_fingerprint", "parse_result_id", "validation_state", "blocker_code"})
    legacy_job_v7 = tuple(column for column in TRANSFER_COLUMNS["durable_job"] if column not in {"parent_job_id", "parse_result_id", "validation_state", "blocker_code"})
    legacy_job_v8 = tuple(column for column in TRANSFER_COLUMNS["durable_job"] if column not in {"parse_result_id", "validation_state", "blocker_code"})
    normalized_jobs = []
    for row in tables["durable_job"]:
        if isinstance(row, dict) and tuple(row) == legacy_job_v6:
            fingerprint = hashlib.sha256(json.dumps(
                {"job_id": row["job_id"], "idempotency_key": row["idempotency_key"]}, sort_keys=True,
            ).encode("utf-8")).hexdigest()
            normalized_jobs.append({**row, "parent_job_id": None, "request_fingerprint": fingerprint})
        elif isinstance(row, dict) and tuple(row) == legacy_job_v7:
            normalized_jobs.append({**row, "parent_job_id": None})
        elif isinstance(row, dict) and tuple(row) == legacy_job_v8:
            normalized_jobs.append({**row, "parse_result_id": None, "validation_state": None, "blocker_code": None})
        else:
            normalized_jobs.append(row)
    tables["durable_job"] = normalized_jobs
    tables.setdefault("durable_job_retry", [])
    tables.setdefault("jira_integration_revision", [])
    tables.setdefault("jira_integration_audit", [])
    tables.setdefault("jira_mapping_revision", [])
    tables.setdefault("jira_preview_snapshot", [])
    tables.setdefault("jira_creation_intent", [])
    tables.setdefault("jira_dispatch_attempt", [])
    tables.setdefault("jira_dispatch_outcome", [])
    tables.setdefault("jira_dispatch_audit", [])
    tables.setdefault("jira_reconciliation_evidence", [])
    tables.setdefault("jira_reconciliation_decision", [])


def _validate_jira_tables(tables, workspace_key):
    safe_text = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/# -]{0,255}\Z")
    site = re.compile(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net\Z")
    project = re.compile(r"[A-Z][A-Z0-9_]{1,29}\Z")
    secret = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
    revisions = {}
    for row in tables["jira_integration_revision"]:
        if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS["jira_integration_revision"]:
            raise MigrationError("transfer Jira integration revision row is invalid")
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["jira_integration_revision"]}
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["revision"], int) or isinstance(decoded["revision"], bool) or decoded["revision"] < 1
                or not isinstance(decoded["site"], str) or not site.fullmatch(decoded["site"])
                or not isinstance(decoded["project_key"], str) or not project.fullmatch(decoded["project_key"])
                or (decoded["project_id"] is not None and not safe_text.fullmatch(decoded["project_id"]))
                or not isinstance(decoded["issue_type"], str) or not safe_text.fullmatch(decoded["issue_type"])
                or (decoded["issue_type_id"] is not None and not safe_text.fullmatch(decoded["issue_type_id"]))
                or not isinstance(decoded["secret_reference"], str) or not secret.fullmatch(decoded["secret_reference"])
                or (decoded["credential_version"] is not None and not safe_text.fullmatch(decoded["credential_version"]))
                or decoded["validation_state"] not in {"unvalidated", "valid", "failed"}
                or not isinstance(decoded["enabled"], int) or isinstance(decoded["enabled"], bool) or decoded["enabled"] not in (0, 1)
                or decoded["enabled"] == 1 and decoded["validation_state"] != "valid"
                or (decoded["validated_at"] is not None and not _valid_timestamp(decoded["validated_at"]))
                or not isinstance(decoded["actor_ref"], str) or not safe_text.fullmatch(decoded["actor_ref"])
                or not _valid_timestamp(decoded["created_at"])):
            raise MigrationError("transfer Jira integration revision is invalid")
        try:
            diagnostics = json.loads(decoded["diagnostics"])
        except (TypeError, ValueError, UnicodeError) as exc:
            raise MigrationError("transfer Jira diagnostics are invalid") from exc
        if (not isinstance(diagnostics, list) or any(not isinstance(item, dict) for item in diagnostics)
                or any(set(item) - {"code", "message", "permissions"} for item in diagnostics)
                or any(not isinstance(item.get("code"), str) or not safe_text.fullmatch(item["code"])
                       or not isinstance(item.get("message"), str) or not safe_text.fullmatch(item["message"])
                       or ("permissions" in item and (not isinstance(item["permissions"], list)
                                                       or any(not isinstance(value, str) or not safe_text.fullmatch(value)
                                                              for value in item["permissions"])))
                       for item in diagnostics)):
            raise MigrationError("transfer Jira diagnostics are invalid")
        if decoded["revision"] in revisions:
            raise MigrationError("transfer Jira revisions are duplicated")
        revisions[decoded["revision"]] = decoded
    audit_ids = set()
    for row in tables["jira_integration_audit"]:
        if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS["jira_integration_audit"]:
            raise MigrationError("transfer Jira integration audit row is invalid")
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["jira_integration_audit"]}
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0 or decoded["id"] in audit_ids
                or decoded["workspace_key"] != workspace_key
                or not any(item["id"] == decoded["integration_revision_id"] for item in revisions.values())
                or decoded["action"] not in {"save", "validate", "enable", "disable", "failure"}
                or not isinstance(decoded["outcome"], str) or not safe_text.fullmatch(decoded["outcome"])
                or not isinstance(decoded["code"], str) or not safe_text.fullmatch(decoded["code"])
                or not isinstance(decoded["actor_ref"], str) or not safe_text.fullmatch(decoded["actor_ref"])
                or not isinstance(decoded["request_id"], str) or not safe_text.fullmatch(decoded["request_id"])
                or not _valid_timestamp(decoded["created_at"])):
            raise MigrationError("transfer Jira audit row is invalid")
        audit_ids.add(decoded["id"])


def _validate_mapping_preview_tables(tables, workspace_key):
    safe = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/# -]{0,255}\Z")
    custom = re.compile(r"customfield_[0-9]+\Z")
    mapping_fields = frozenset({"id", "title", "description", "acceptance_criteria", "source_url", "gap_id",
                                "owner", "due_date", "status", "scope", "links"})

    def safe_snapshot_json(value, depth=0):
        if depth > 12:
            return False
        if isinstance(value, dict):
            return all(
                isinstance(key, str) and key.casefold() not in {"password", "secret", "token", "authorization",
                                                                  "provider_response", "prompt", "source_text"}
                and safe_snapshot_json(item, depth + 1)
                for key, item in value.items()
            )
        if isinstance(value, list):
            return len(value) <= 1000 and all(safe_snapshot_json(item, depth + 1) for item in value)
        if isinstance(value, str):
            return len(value) <= 200000
        return value is None or isinstance(value, (bool, int, float))
    sources = {"environment-default", "product"}
    revisions = {}
    for row in tables["jira_mapping_revision"]:
        if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS["jira_mapping_revision"]:
            raise MigrationError("transfer Jira mapping revision row is invalid")
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["jira_mapping_revision"]}
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["revision"], int) or decoded["revision"] < 1
                or decoded["source"] not in sources
                or not isinstance(decoded["actor_ref"], str) or not safe.fullmatch(decoded["actor_ref"])
                or not isinstance(decoded["request_id"], str) or not safe.fullmatch(decoded["request_id"])
                or not _valid_timestamp(decoded["created_at"])):
            raise MigrationError("transfer Jira mapping revision is invalid")
        try:
            mapping = json.loads(decoded["mapping"])
            required = json.loads(decoded["required_fields"])
        except (TypeError, ValueError, UnicodeError) as exc:
            raise MigrationError("transfer Jira mapping JSON is invalid") from exc
        if (not isinstance(mapping, dict) or len(mapping) > 100
                or any(not isinstance(field, str) or not custom.fullmatch(field)
                       or not isinstance(source, str) or source not in mapping_fields
                       for field, source in mapping.items())
                or not isinstance(required, list) or any(not isinstance(field, str) or not field or not safe.fullmatch(field) for field in required)):
            raise MigrationError("transfer Jira mapping values are invalid")
        if decoded["revision"] in revisions:
            raise MigrationError("transfer Jira mapping revisions are duplicated")
        revisions[decoded["revision"]] = decoded
    snapshots = set()
    for row in tables["jira_preview_snapshot"]:
        if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS["jira_preview_snapshot"]:
            raise MigrationError("transfer Jira preview snapshot row is invalid")
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["jira_preview_snapshot"]}
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["snapshot_id"], str) or not re.fullmatch(r"jprev_[a-f0-9]{32}", decoded["snapshot_id"])
                or decoded["snapshot_id"] in snapshots
                or not isinstance(decoded["target_revision"], int) or isinstance(decoded["target_revision"], bool) or decoded["target_revision"] < 1
                or not isinstance(decoded["mapping_revision"], int) or isinstance(decoded["mapping_revision"], bool) or decoded["mapping_revision"] not in revisions
                or not isinstance(decoded["assessment"], int) or isinstance(decoded["assessment"], bool) or decoded["assessment"] < 1
                or not isinstance(decoded["assessment_revision"], int) or isinstance(decoded["assessment_revision"], bool) or decoded["assessment_revision"] < 1
                or not isinstance(decoded["eligible"], int) or isinstance(decoded["eligible"], bool) or decoded["eligible"] not in (0, 1)
                or not isinstance(decoded["actor_ref"], str) or not safe.fullmatch(decoded["actor_ref"])
                or not isinstance(decoded["request_id"], str) or not safe.fullmatch(decoded["request_id"])
                or (decoded["membership_version"] is not None and (not isinstance(decoded["membership_version"], int) or decoded["membership_version"] < 1))
                or not _valid_timestamp(decoded["created_at"])):
            raise MigrationError("transfer Jira preview snapshot is invalid")
        try:
            story_pins = json.loads(decoded["story_pins"])
            payload = json.loads(decoded["payload"])
            diagnostics = json.loads(decoded["diagnostics"])
        except (TypeError, ValueError, UnicodeError) as exc:
            raise MigrationError("transfer Jira preview JSON is invalid") from exc
        if (not isinstance(story_pins, list) or any(not isinstance(pin, dict) or set(pin) != {"story_id", "revision", "digest"}
                                                       or not isinstance(pin["story_id"], str)
                                                       or not isinstance(pin["revision"], int) or pin["revision"] < 1
                                                       or not isinstance(pin["digest"], str) or not re.fullmatch(r"[a-f0-9]{64}", pin["digest"])
                                                       for pin in story_pins)
                or not isinstance(payload, list) or not safe_snapshot_json(payload)
                or any(not isinstance(item, dict) or set(item) != {"story_id", "marker", "payload"}
                       or not isinstance(item["story_id"], str)
                       or not re.fullmatch(r"rbi-[a-f0-9]{32}", item["marker"])
                       or not isinstance(item["payload"], dict)
                       for item in payload)
                or not isinstance(diagnostics, list) or not safe_snapshot_json(diagnostics)
                or any(not isinstance(item, dict)
                       or not set(item) <= {"story_id", "field", "code", "message"}
                       or any(not isinstance(item.get(key), str) or not safe.fullmatch(item[key])
                              for key in item if key in {"story_id", "field", "code", "message"})
                       for item in diagnostics)):
            raise MigrationError("transfer Jira preview content is invalid")
        snapshots.add(decoded["snapshot_id"])


def _validate_dispatch_tables(tables, workspace_key):
    """Validate dispatch evidence without permitting provider or document content."""
    safe = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/# -]{0,255}\Z")
    opaque = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
    project = re.compile(r"[A-Z][A-Z0-9_]{1,29}\Z")
    site = re.compile(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net\Z")
    marker = re.compile(r"rbi-[a-f0-9]{32}\Z")
    digest = re.compile(r"[a-f0-9]{64}\Z")
    intents = {}
    for row in tables["jira_creation_intent"]:
        if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS["jira_creation_intent"]:
            raise MigrationError("transfer Jira creation intent row is invalid")
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["jira_creation_intent"]}
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["intent_id"], str) or not opaque.fullmatch(decoded["intent_id"])
                or not isinstance(decoded["snapshot_id"], str) or not re.fullmatch(r"jprev_[a-f0-9]{32}", decoded["snapshot_id"])
                or not isinstance(decoded["target_revision"], int) or decoded["target_revision"] < 1
                or not isinstance(decoded["site"], str) or not site.fullmatch(decoded["site"])
                or not isinstance(decoded["project_key"], str) or not project.fullmatch(decoded["project_key"])
                or not isinstance(decoded["project_id"], str) or not opaque.fullmatch(decoded["project_id"])
                or not isinstance(decoded["issue_type"], str) or not safe.fullmatch(decoded["issue_type"])
                or not isinstance(decoded["issue_type_id"], str) or not opaque.fullmatch(decoded["issue_type_id"])
                or not isinstance(decoded["mapping_revision"], int) or decoded["mapping_revision"] < 1
                or not isinstance(decoded["assessment"], int) or decoded["assessment"] < 1
                or not isinstance(decoded["assessment_revision"], int) or decoded["assessment_revision"] < 1
                or not isinstance(decoded["story_id"], str) or not opaque.fullmatch(decoded["story_id"])
                or not isinstance(decoded["story_revision"], int) or decoded["story_revision"] < 1
                or not isinstance(decoded["story_digest"], str) or not digest.fullmatch(decoded["story_digest"])
                or not isinstance(decoded["marker"], str) or not marker.fullmatch(decoded["marker"])
                or not isinstance(decoded["compliance_approval_revision"], int) or decoded["compliance_approval_revision"] < 1
                or not isinstance(decoded["product_approval_revision"], int) or decoded["product_approval_revision"] < 1
                or (decoded["membership_version"] is not None and (not isinstance(decoded["membership_version"], int) or decoded["membership_version"] < 1))
                or not isinstance(decoded["actor_ref"], str) or not safe.fullmatch(decoded["actor_ref"])
                or not _valid_timestamp(decoded["created_at"])):
            raise MigrationError("transfer Jira creation intent is invalid")
        if decoded["intent_id"] in intents:
            raise MigrationError("transfer Jira creation intents are duplicated")
        intents[decoded["intent_id"]] = decoded
    attempts = {}
    idempotency = set()
    for row in tables["jira_dispatch_attempt"]:
        if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS["jira_dispatch_attempt"]:
            raise MigrationError("transfer Jira dispatch attempt row is invalid")
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["jira_dispatch_attempt"]}
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or not isinstance(decoded["attempt_id"], str) or not opaque.fullmatch(decoded["attempt_id"])
                or decoded["attempt_id"] in attempts or not isinstance(decoded["intent_id"], str)
                or decoded["intent_id"] not in intents or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["idempotency_key"], str) or not safe.fullmatch(decoded["idempotency_key"])
                or decoded["idempotency_key"] in idempotency
                or not isinstance(decoded["request_fingerprint"], str) or not digest.fullmatch(decoded["request_fingerprint"])
                or not isinstance(decoded["request_id"], str) or not safe.fullmatch(decoded["request_id"])
                or not isinstance(decoded["actor_ref"], str) or not safe.fullmatch(decoded["actor_ref"])
                or not isinstance(decoded["attempt_number"], int) or decoded["attempt_number"] < 1
                or not _valid_timestamp(decoded["created_at"])
                or decoded["workspace_key"] != intents[decoded["intent_id"]]["workspace_key"]):
            raise MigrationError("transfer Jira dispatch attempt is invalid")
        attempts[decoded["attempt_id"]] = decoded
        idempotency.add(decoded["idempotency_key"])
    outcomes = {}
    for row in tables["jira_dispatch_outcome"]:
        if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS["jira_dispatch_outcome"]:
            raise MigrationError("transfer Jira dispatch outcome row is invalid")
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["jira_dispatch_outcome"]}
        issue_key = decoded["issue_key"]
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or not isinstance(decoded["attempt_id"], str) or decoded["attempt_id"] not in attempts
                or decoded["attempt_id"] in outcomes or decoded["workspace_key"] != workspace_key
                or decoded["status"] not in {"succeeded", "failed", "uncertain"}
                or (issue_key is not None and (not isinstance(issue_key, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]+-[1-9][0-9]*", issue_key)
                                                or not issue_key.startswith(intents[attempts[decoded["attempt_id"]]["intent_id"]]["project_key"] + "-")))
                or (decoded["issue_url"] is not None and (not isinstance(decoded["issue_url"], str) or not re.fullmatch(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net/browse/[A-Z][A-Z0-9_]+-[1-9][0-9]*", decoded["issue_url"])))
                or (decoded["issue_url"] is not None and (
                    not decoded["issue_url"].startswith(intents[attempts[decoded["attempt_id"]]["intent_id"]]["site"].rstrip("/") + "/browse/")
                    or decoded["issue_url"].rsplit("/", 1)[-1] != issue_key))
                or (decoded["failure_code"] is not None and (not isinstance(decoded["failure_code"], str) or not safe.fullmatch(decoded["failure_code"])))
                or not _valid_timestamp(decoded["created_at"])
                or decoded["status"] == "succeeded" and (issue_key is None or decoded["issue_url"] is None)
                or decoded["status"] != "succeeded" and (issue_key is not None or decoded["issue_url"] is not None)):
            raise MigrationError("transfer Jira dispatch outcome is invalid")
        outcomes[decoded["attempt_id"]] = decoded
    audit_ids = set()
    for row in tables["jira_dispatch_audit"]:
        if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS["jira_dispatch_audit"]:
            raise MigrationError("transfer Jira dispatch audit row is invalid")
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["jira_dispatch_audit"]}
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or decoded["id"] in audit_ids or decoded["workspace_key"] != workspace_key
                or decoded["intent_id"] not in intents
                or (decoded["attempt_id"] is not None and decoded["attempt_id"] not in attempts)
                or (decoded["attempt_id"] is not None and attempts[decoded["attempt_id"]]["intent_id"] != decoded["intent_id"])
                or (decoded["attempt_id"] is not None and attempts[decoded["attempt_id"]]["workspace_key"] != decoded["workspace_key"])
                or not isinstance(decoded["story_id"], str) or not opaque.fullmatch(decoded["story_id"])
                or decoded["event"] not in {"claimed", "outcome_recorded"}
                or not isinstance(decoded["code"], str) or not safe.fullmatch(decoded["code"])
                or not isinstance(decoded["request_id"], str) or not safe.fullmatch(decoded["request_id"])
                or not _valid_timestamp(decoded["created_at"])
                or decoded["event"] == "claimed" and (decoded["attempt_id"] is None or decoded["code"] != "claimed")
                or decoded["event"] == "outcome_recorded" and (
                    decoded["attempt_id"] not in outcomes
                    or decoded["story_id"] != intents[decoded["intent_id"]]["story_id"]
                    or decoded["code"] != (outcomes[decoded["attempt_id"]]["failure_code"] or outcomes[decoded["attempt_id"]]["status"])
                )):
            raise MigrationError("transfer Jira dispatch audit is invalid")
        audit_ids.add(decoded["id"])

    evidence_ids = set()
    for row in tables["jira_reconciliation_evidence"]:
        if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS["jira_reconciliation_evidence"]:
            raise MigrationError("transfer Jira reconciliation evidence row is invalid")
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["jira_reconciliation_evidence"]}
        issue_key = decoded["issue_key"]
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or not isinstance(decoded["evidence_id"], str) or not opaque.fullmatch(decoded["evidence_id"])
                or decoded["evidence_id"] in evidence_ids or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["intent_id"], str) or decoded["intent_id"] not in intents
                or not isinstance(decoded["attempt_id"], str) or decoded["attempt_id"] not in attempts
                or attempts[decoded["attempt_id"]]["intent_id"] != decoded["intent_id"]
                or decoded["status"] not in {"succeeded", "held", "in_progress"}
                or not isinstance(decoded["evidence_code"], str) or not safe.fullmatch(decoded["evidence_code"])
                or (issue_key is not None and (not isinstance(issue_key, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]+-[1-9][0-9]*", issue_key)
                                                or not issue_key.startswith(intents[decoded["intent_id"]]["project_key"] + "-")))
                or (decoded["issue_url"] is not None and (not isinstance(decoded["issue_url"], str) or not re.fullmatch(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net/browse/[A-Z][A-Z0-9_]+-[1-9][0-9]*", decoded["issue_url"])))
                or (decoded["issue_url"] is not None and (
                    not decoded["issue_url"].startswith(intents[decoded["intent_id"]]["site"].rstrip("/") + "/browse/")
                    or decoded["issue_url"].rsplit("/", 1)[-1] != issue_key))
                or decoded["status"] == "succeeded" and (issue_key is None or decoded["issue_url"] is None)
                or decoded["status"] != "succeeded" and (issue_key is not None or decoded["issue_url"] is not None)
                or not isinstance(decoded["actor_ref"], str) or not safe.fullmatch(decoded["actor_ref"])
                or not isinstance(decoded["request_id"], str) or not safe.fullmatch(decoded["request_id"])
                or not _valid_timestamp(decoded["created_at"])):
            raise MigrationError("transfer Jira reconciliation evidence is invalid")
        evidence_ids.add(decoded["evidence_id"])
    decision_ids = set()
    for row in tables["jira_reconciliation_decision"]:
        if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS["jira_reconciliation_decision"]:
            raise MigrationError("transfer Jira reconciliation decision row is invalid")
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["jira_reconciliation_decision"]}
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or not isinstance(decoded["decision_id"], str) or not opaque.fullmatch(decoded["decision_id"])
                or decoded["decision_id"] in decision_ids or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["intent_id"], str) or decoded["intent_id"] not in intents
                or not isinstance(decoded["attempt_id"], str) or decoded["attempt_id"] not in attempts
                or attempts[decoded["attempt_id"]]["intent_id"] != decoded["intent_id"]
                or decoded["decision"] not in {"hold", "abandon"}
                or not isinstance(decoded["rationale"], str) or not safe.fullmatch(decoded["rationale"])
                or not isinstance(decoded["actor_ref"], str) or not safe.fullmatch(decoded["actor_ref"])
                or not isinstance(decoded["request_id"], str) or not safe.fullmatch(decoded["request_id"])
                or not _valid_timestamp(decoded["created_at"])):
            raise MigrationError("transfer Jira reconciliation decision is invalid")
        decision_ids.add(decoded["decision_id"])


def _membership_text(value, maximum):
    return isinstance(value, str) and 0 < len(value) <= maximum and not any(ord(char) < 32 for char in value)


def _validate_membership_tables(tables, workspace_key):
    rows = tables["workspace_membership"]
    by_id = {}
    for row in rows:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["workspace_membership"]}
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["identity_ref"], str) or not MEMBERSHIP_IDENTITY.fullmatch(decoded["identity_ref"])
                or not _membership_text(decoded["issuer"], 512)
                or decoded["role"] not in MEMBERSHIP_ROLES
                or decoded["active"] not in (0, 1)
                or not isinstance(decoded["version"], int) or isinstance(decoded["version"], bool) or decoded["version"] < 1
                or not _membership_text(decoded["actor_ref"], 256)
                or not _membership_text(decoded["reason"], 2000)
                or not _membership_text(decoded["created_at"], 128)
                or not _membership_text(decoded["updated_at"], 128)):
            raise MigrationError("transfer membership row is invalid")
        if decoded["grants"] is not None:
            try:
                grants = json.loads(decoded["grants"])
            except (TypeError, ValueError, UnicodeError) as exc:
                raise MigrationError("transfer membership grants are invalid") from exc
            if (not isinstance(grants, list) or not grants
                    or any(not _membership_text(item, 300) for item in grants)
                    or len(set(grants)) != len(grants)):
                raise MigrationError("transfer membership grants are invalid")
        if decoded["id"] in by_id:
            raise MigrationError("transfer membership IDs are duplicated")
        by_id[decoded["id"]] = decoded
    for row in by_id.values():
        previous_id = row["previous_id"]
        if previous_id is not None:
            previous = by_id.get(previous_id)
            if (not isinstance(previous_id, int) or isinstance(previous_id, bool) or previous_id <= 0
                    or previous is None or previous["identity_ref"] != row["identity_ref"]
                    or previous["issuer"] != row["issuer"] or previous["version"] != row["version"] - 1):
                raise MigrationError("transfer membership history is invalid")
    audit_ids = set()
    for row in tables["membership_audit"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["membership_audit"]}
        membership = by_id.get(decoded["membership_id"])
        if (not isinstance(decoded["id"], int) or isinstance(decoded["id"], bool) or decoded["id"] <= 0
                or decoded["id"] in audit_ids or decoded["workspace_key"] != workspace_key
                or membership is None or decoded["identity_ref"] != membership["identity_ref"]
                or decoded["issuer"] != membership["issuer"] or decoded["action"] not in MEMBERSHIP_ACTIONS
                or not _membership_text(decoded["actor_ref"], 256)
                or not _membership_text(decoded["reason"], 2000)
                or not _membership_text(decoded["request_id"], 64)
                or not _membership_text(decoded["created_at"], 128)):
            raise MigrationError("transfer membership audit row is invalid")
        audit_ids.add(decoded["id"])


def _validate_job_tables(tables, workspace_key):
    jobs = {}
    safe_key = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
    safe_version = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
    for row in tables["durable_job"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["durable_job"]}
        if (not isinstance(decoded["job_id"], str) or not re.fullmatch(r"job_[a-f0-9]{32}", decoded["job_id"])
                or decoded["workspace_key"] != workspace_key
                or (decoded["parent_job_id"] is not None and (not isinstance(decoded["parent_job_id"], str) or not re.fullmatch(r"job_[a-f0-9]{32}", decoded["parent_job_id"])))
                or not isinstance(decoded["run_id"], str) or not re.fullmatch(r"run_[a-f0-9]{32}", decoded["run_id"])
                or not isinstance(decoded["idempotency_key"], str) or not safe_key.fullmatch(decoded["idempotency_key"])
                or not isinstance(decoded["request_fingerprint"], str) or not re.fullmatch(r"[a-f0-9]{64}", decoded["request_fingerprint"])
                or not isinstance(decoded["envelope"], str) or not isinstance(decoded["entity"], str) or len(decoded["entity"]) > 300
                or decoded["stage"] not in {"extraction", "ocr", "model_proposal"}
                or decoded["status"] not in {"queued", "running", "completed", "failed", "blocked"}
                or decoded["current_stage"] != decoded["stage"]
                or not isinstance(decoded["source_id"], int) or decoded["source_id"] < 1
                or not isinstance(decoded["source_version"], int) or decoded["source_version"] < 1
                or not isinstance(decoded["source_digest"], str) or not re.fullmatch(r"[a-f0-9]{64}", decoded["source_digest"])
                or (decoded["parse_result_id"] is not None and (not isinstance(decoded["parse_result_id"], str) or not re.fullmatch(r"parse_[a-f0-9]{32}", decoded["parse_result_id"])))
                or (decoded["assessment"] is not None and (not isinstance(decoded["assessment"], int) or decoded["assessment"] < 1))
                or (decoded["assessment"] is not None and (not isinstance(decoded["assessment_revision"], int) or decoded["assessment_revision"] < 1))
                or any(not isinstance(decoded[field], str) or not safe_version.fullmatch(decoded[field]) for field in ("parser_version", "model_version", "template_version", "configuration_version"))
                or (decoded["validation_state"] is not None and decoded["validation_state"] not in {"not_run", "valid", "blocked"})
                or (decoded["blocker_code"] is not None and (not isinstance(decoded["blocker_code"], str) or not safe_key.fullmatch(decoded["blocker_code"])))
                or not isinstance(decoded["progress"], int) or not 0 <= decoded["progress"] <= 100
                or not isinstance(decoded["retry_count"], int) or not 0 <= decoded["retry_count"] <= 10
                or not isinstance(decoded["max_retries"], int) or not 0 <= decoded["max_retries"] <= 10
                or not isinstance(decoded["correlation_id"], str) or not safe_key.fullmatch(decoded["correlation_id"])):
            raise MigrationError("transfer durable job row is invalid")
        try:
            envelope = json.loads(decoded["envelope"])
            if (not isinstance(envelope, dict) or envelope.get("workspace_key") != workspace_key
                    or not isinstance(envelope.get("identity_ref"), str) or not isinstance(envelope.get("operation"), str)):
                raise ValueError
            for field in ("profile_snapshot", "baseline_snapshot"):
                if decoded[field] is not None and not isinstance(json.loads(decoded[field]), dict):
                    raise ValueError
        except (TypeError, ValueError, UnicodeError) as exc:
            raise MigrationError("transfer durable job JSON is invalid") from exc
        if decoded["job_id"] in jobs:
            raise MigrationError("transfer durable job IDs are duplicated")
        jobs[decoded["job_id"]] = decoded
    if any(row["parent_job_id"] is not None and row["parent_job_id"] not in jobs for row in jobs.values()):
        raise MigrationError("transfer durable job parent is missing")
    stage_keys = set()
    for row in tables["durable_job_stage"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["durable_job_stage"]}
        if (decoded["job_id"] not in jobs or decoded["run_id"] != jobs[decoded["job_id"]]["run_id"]
                or decoded["stage"] != jobs[decoded["job_id"]]["stage"]
                or not isinstance(decoded["ordinal"], int) or decoded["ordinal"] < 1
                or decoded["status"] not in {"queued", "running", "completed", "failed", "blocked"}
                or not isinstance(decoded["progress"], int) or not 0 <= decoded["progress"] <= 100
                or not isinstance(decoded["attempts"], int) or decoded["attempts"] < 0
                or not isinstance(decoded["retry_count"], int) or decoded["retry_count"] < 0
                or not isinstance(decoded["idempotency_key"], str) or not safe_key.fullmatch(decoded["idempotency_key"])
                or decoded["idempotency_key"] in stage_keys):
            raise MigrationError("transfer durable job stage is invalid")
        stage_keys.add(decoded["idempotency_key"])
    audit_keys = set()
    for row in tables["durable_job_audit"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["durable_job_audit"]}
        if (decoded["job_id"] not in jobs or decoded["workspace_key"] != workspace_key
                or decoded["run_id"] != jobs[decoded["job_id"]]["run_id"]
                or not isinstance(decoded["stage"], str) or decoded["stage"] != jobs[decoded["job_id"]]["stage"]
                or not isinstance(decoded["event"], str) or not safe_key.fullmatch(decoded["event"])
                or not isinstance(decoded["idempotency_key"], str) or not safe_key.fullmatch(decoded["idempotency_key"])
                or decoded["idempotency_key"] in audit_keys):
            raise MigrationError("transfer durable job audit is invalid")
        audit_keys.add(decoded["idempotency_key"])
    retry_keys = set()
    for row in tables["durable_job_retry"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["durable_job_retry"]}
        if (decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["request_key"], str) or not safe_key.fullmatch(decoded["request_key"])
                or not isinstance(decoded["request_fingerprint"], str) or not re.fullmatch(r"[a-f0-9]{64}", decoded["request_fingerprint"])
                or decoded["prior_job_id"] not in jobs or decoded["result_job_id"] not in jobs
                or decoded["stage"] != jobs[decoded["prior_job_id"]]["stage"]
                or decoded["stage"] != jobs[decoded["result_job_id"]]["stage"]
                or decoded["mode"] not in {"same_run", "new_run", "manual_review"}
                or decoded["request_key"] in retry_keys):
            raise MigrationError("transfer durable job retry is invalid")
        if decoded["mode"] in {"same_run", "manual_review"} and decoded["result_job_id"] != decoded["prior_job_id"]:
            raise MigrationError("transfer durable job retry lineage is invalid")
        if decoded["mode"] == "new_run" and jobs[decoded["result_job_id"]]["parent_job_id"] != decoded["prior_job_id"]:
            raise MigrationError("transfer durable job retry parent is invalid")
        retry_keys.add(decoded["request_key"])
    alert_keys = set()
    safe_ref = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/#-]{0,255}\Z")
    for row in tables["processing_alert"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["processing_alert"]}
        if (decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["alert_key"], str) or not re.fullmatch(r"alert_[a-f0-9]{32}", decoded["alert_key"])
                or decoded["alert_key"] in alert_keys
                or decoded["severity"] not in {"warning", "critical"}
                or any(not isinstance(decoded[field], str) or not safe_key.fullmatch(decoded[field])
                       for field in ("component", "metric", "correlation_id"))
                or not isinstance(decoded["runbook_ref"], str) or not safe_ref.fullmatch(decoded["runbook_ref"])
                or not _finite_number(decoded["observed_value"])
                or not _finite_number(decoded["threshold"])
                or not isinstance(decoded["occurrences"], int) or isinstance(decoded["occurrences"], bool) or decoded["occurrences"] < 1
                or not _valid_timestamp(decoded["first_seen_at"])
                or not _valid_timestamp(decoded["last_seen_at"])):
            raise MigrationError("transfer processing alert is invalid")
        alert_keys.add(decoded["alert_key"])


def _validate_scenario_tables(tables, workspace_key):
    """Validate scenario history without importing document or PRD content."""
    from ..scenarios import ScenarioError, _fingerprint, validate_manifest

    safe_code = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
    manifests = {}
    forbidden = {"body_text", "source_text", "quote", "excerpt", "document", "prd", "raw"}

    def contains_forbidden(value):
        if isinstance(value, dict):
            return any(key.casefold() in forbidden or contains_forbidden(item) for key, item in value.items())
        if isinstance(value, list):
            return any(contains_forbidden(item) for item in value)
        return False

    for row in tables["scenario_manifest"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["scenario_manifest"]}
        if (not isinstance(decoded["id"], int) or decoded["id"] <= 0
                or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["manifest_id"], str) or not safe_code.fullmatch(decoded["manifest_id"])
                or not isinstance(decoded["version"], int) or decoded["version"] < 1
                or not isinstance(decoded["digest"], str) or not re.fullmatch(r"[a-f0-9]{64}", decoded["digest"])
                or not isinstance(decoded["manifest"], str) or len(decoded["manifest"]) > 300000
                or not isinstance(decoded["actor_ref"], str) or len(decoded["actor_ref"]) > 256
                or not isinstance(decoded["request_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z", decoded["request_id"])
                or not _valid_timestamp(decoded["created_at"])):
            raise MigrationError("transfer scenario manifest is invalid")
        try:
            manifest = json.loads(decoded["manifest"])
        except (TypeError, ValueError, UnicodeError) as exc:
            raise MigrationError("transfer scenario manifest JSON is invalid") from exc
        if (not isinstance(manifest, dict) or manifest.get("manifest_id") != decoded["manifest_id"]
                or manifest.get("version") != decoded["version"] or contains_forbidden(manifest)
                or hashlib.sha256(decoded["manifest"].encode()).hexdigest() != decoded["digest"]):
            raise MigrationError("transfer scenario manifest integrity is invalid")
        try:
            normalized = validate_manifest(manifest)
        except ScenarioError as exc:
            raise MigrationError("transfer scenario manifest is not representative") from exc
        key = (decoded["manifest_id"], decoded["version"])
        if key in manifests:
            raise MigrationError("transfer scenario manifest is duplicated")
        manifests[key] = (decoded, normalized)

    run_keys = set()
    for row in tables["scenario_run"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["scenario_run"]}
        key = (decoded["manifest_id"], decoded["manifest_version"], decoded["scenario_id"])
        manifest_record = manifests.get((decoded["manifest_id"], decoded["manifest_version"]))
        expected = next((item for item in manifest_record[1]["scenarios"]
                         if item["scenario_id"] == decoded["scenario_id"]), None) if manifest_record else None
        if (not isinstance(decoded["id"], int) or decoded["id"] <= 0
                or not isinstance(decoded["run_id"], str) or not re.fullmatch(r"srun_[a-f0-9]{32}\Z", decoded["run_id"])
                or decoded["workspace_key"] != workspace_key or (decoded["manifest_id"], decoded["manifest_version"]) not in manifests
                or expected is None
                or decoded["expected_outcome"] != expected["expected_outcome"]
                or decoded["scenario_fingerprint"] != _fingerprint(decoded["manifest_id"], decoded["manifest_version"], expected)
                or not isinstance(decoded["manifest_version"], int) or decoded["manifest_version"] < 1
                or not isinstance(decoded["scenario_id"], str) or not safe_code.fullmatch(decoded["scenario_id"])
                or not isinstance(decoded["scenario_fingerprint"], str) or not re.fullmatch(r"[a-f0-9]{64}\Z", decoded["scenario_fingerprint"])
                or decoded["status"] not in {"passed", "blocked", "incomplete", "failed"}
                or decoded["expected_outcome"] not in {"passed", "blocked", "incomplete"}
                or decoded["observed_outcome"] not in {"passed", "blocked", "incomplete"}
                or (decoded["blocker_code"] is not None and (not isinstance(decoded["blocker_code"], str) or not safe_code.fullmatch(decoded["blocker_code"])))
                or not isinstance(decoded["trace"], str) or len(decoded["trace"]) > 300000
                or not isinstance(decoded["actor_ref"], str) or len(decoded["actor_ref"]) > 256
                or not isinstance(decoded["request_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z", decoded["request_id"])
                or not _valid_timestamp(decoded["created_at"]) or key in run_keys):
            raise MigrationError("transfer scenario run is invalid")
        try:
            trace = json.loads(decoded["trace"])
        except (TypeError, ValueError, UnicodeError) as exc:
            raise MigrationError("transfer scenario trace JSON is invalid") from exc
        required_traces = set(expected["required_traces"]) if expected else set()
        unsupported = trace.get("unsupported", {}) if isinstance(trace, dict) else {}
        if (not isinstance(trace, dict) or contains_forbidden(trace)
                or any(not isinstance(trace.get(name), dict)
                       or trace[name].get("status") not in {"passed", "failed", "missing", "not_run"}
                       for name in required_traces)
                or not isinstance(unsupported, dict)
                or any(not isinstance(unsupported.get(name, 0), int) or unsupported.get(name, 0) < 0
                       for name in ("draft", "approved", "exported"))):
            raise MigrationError("transfer scenario trace contains restricted content")
        run_keys.add(key)


def _validate_security_acceptance_tables(tables, workspace_key):
    """Validate security acceptance history without accepting protected content."""
    from ..security_acceptance import SecurityAcceptanceError, validate_manifest, validate_result

    manifests = {}
    for row in tables["security_acceptance_manifest"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["security_acceptance_manifest"]}
        if (not isinstance(decoded["id"], int) or decoded["id"] <= 0
                or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["manifest_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["manifest_id"])
                or not isinstance(decoded["version"], int) or isinstance(decoded["version"], bool) or decoded["version"] < 1
                or not isinstance(decoded["digest"], str) or not re.fullmatch(r"[a-f0-9]{64}\Z", decoded["digest"])
                or decoded["evidence_mode"] not in {"deterministic_local", "staging_provider", "combined"}
                or not isinstance(decoded["scope"], str) or len(decoded["scope"]) > 10000
                or not isinstance(decoded["manifest"], str) or len(decoded["manifest"]) > 500000
                or not isinstance(decoded["actor_ref"], str) or not decoded["actor_ref"] or len(decoded["actor_ref"]) > 256
                or not isinstance(decoded["request_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z", decoded["request_id"])
                or not _valid_timestamp(decoded["created_at"])):
            raise MigrationError("transfer security acceptance manifest is invalid")
        try:
            manifest = json.loads(decoded["manifest"])
            scope = json.loads(decoded["scope"])
            normalized = validate_manifest(manifest, workspace_key)
        except (TypeError, ValueError, UnicodeError, SecurityAcceptanceError) as exc:
            raise MigrationError("transfer security acceptance manifest is invalid") from exc
        if (normalized["manifest_id"] != decoded["manifest_id"] or normalized["version"] != decoded["version"]
                or normalized["evidence_mode"] != decoded["evidence_mode"]
                or scope != normalized["scope"]
                or hashlib.sha256(decoded["manifest"].encode()).hexdigest() != decoded["digest"]):
            raise MigrationError("transfer security acceptance manifest integrity is invalid")
        key = (decoded["manifest_id"], decoded["version"])
        if key in manifests:
            raise MigrationError("transfer security acceptance manifest is duplicated")
        manifests[key] = normalized

    result_keys = set()
    for row in tables["security_acceptance_result"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["security_acceptance_result"]}
        manifest = manifests.get((decoded["manifest_id"], decoded["manifest_version"]))
        control = next((item for item in manifest["controls"]
                        if item["test_id"] == decoded["test_id"] and item["control_code"] == decoded["control_code"]), None) if manifest else None
        if (not isinstance(decoded["id"], int) or decoded["id"] <= 0
                or not isinstance(decoded["result_id"], str) or not re.fullmatch(r"sacc_[a-f0-9]{32}\Z", decoded["result_id"])
                or decoded["workspace_key"] != workspace_key or control is None
                or decoded["category"] != control["category"] or bool(decoded["mandatory"]) != control["mandatory"]
                or decoded["expected_outcome"] != control["expected_outcome"]
                or decoded["outcome"] not in {"passed", "denied", "failed", "incomplete"}
                or decoded["evidence_source"] != control["evidence_source"]
                or not isinstance(decoded["correlation_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z", decoded["correlation_id"])
                or not isinstance(decoded["actor_ref"], str) or not decoded["actor_ref"] or len(decoded["actor_ref"]) > 256
                or not _valid_timestamp(decoded["timestamp"])
                or (decoded["audit_code"] is not None and (not isinstance(decoded["audit_code"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["audit_code"])))
                or decoded["audit_recorded"] not in (0, 1) or decoded["disclosed"] not in (0, 1)
                or not isinstance(decoded["owner"], str) or not decoded["owner"] or len(decoded["owner"]) > 256
                or not isinstance(decoded["next_action"], str) or not decoded["next_action"] or len(decoded["next_action"]) > 512
                or not isinstance(decoded["result_fingerprint"], str) or not re.fullmatch(r"[a-f0-9]{64}\Z", decoded["result_fingerprint"])
                or not isinstance(decoded["result"], str) or len(decoded["result"]) > 10000):
            raise MigrationError("transfer security acceptance result is invalid")
        try:
            result = json.loads(decoded["result"])
            provider_envelope = None
            if decoded["evidence_source"] == "staging_provider":
                provider_envelope = {
                    "validated": True,
                    "evidence_id": result.get("provider_evidence_id"),
                    "operator_ref": result.get("provider_operator_ref"),
                    "issued_at": result.get("provider_issued_at"),
                }
            safe_result = validate_result(result, control, workspace_key, provider_envelope)
        except (TypeError, ValueError, UnicodeError, SecurityAcceptanceError) as exc:
            raise MigrationError("transfer security acceptance result is invalid") from exc
        expected_fingerprint = hashlib.sha256(json.dumps(safe_result, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if expected_fingerprint != decoded["result_fingerprint"]:
            raise MigrationError("transfer security acceptance result integrity is invalid")
        key = (decoded["manifest_id"], decoded["manifest_version"], decoded["test_id"], decoded["control_code"])
        if key in result_keys:
            raise MigrationError("transfer security acceptance result is duplicated")
        result_keys.add(key)


def _validate_recovery_performance_tables(tables, workspace_key):
    """Validate immutable recovery/performance projections without provider payloads."""
    from ..recovery_performance import RecoveryPerformanceError, validate_record

    seen = set()
    for row in tables["recovery_performance_acceptance"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["recovery_performance_acceptance"]}
        if (not isinstance(decoded["id"], int) or decoded["id"] <= 0
                or not isinstance(decoded["acceptance_id"], str) or not re.fullmatch(r"rpa_[a-f0-9]{32}\Z", decoded["acceptance_id"])
                or not isinstance(decoded["workspace_key"], str) or decoded["workspace_key"] != workspace_key
                or decoded["recovery_source"] not in {"deterministic_local", "staging_provider"}
                or decoded["performance_source"] not in {"deterministic_local", "staging_provider"}
                or decoded["status"] not in {"ready", "blocked", "incomplete"}
                or not isinstance(decoded["owner"], str) or not decoded["owner"] or len(decoded["owner"]) > 512
                or not isinstance(decoded["remediation"], str) or not decoded["remediation"] or len(decoded["remediation"]) > 512
                or not isinstance(decoded["correlation_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["correlation_id"])
                or not isinstance(decoded["fingerprint"], str) or not re.fullmatch(r"[a-f0-9]{64}\Z", decoded["fingerprint"])
                or not isinstance(decoded["actor_ref"], str) or not decoded["actor_ref"] or len(decoded["actor_ref"]) > 256
                or not isinstance(decoded["request_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["request_id"])
                or not _valid_timestamp(decoded["created_at"])):
            raise MigrationError("transfer recovery performance acceptance is invalid")
        try:
            validate_record(decoded, workspace_key)
        except (TypeError, ValueError, UnicodeError, RecoveryPerformanceError) as exc:
            raise MigrationError("transfer recovery performance acceptance is invalid") from exc
        key = (decoded["workspace_key"], decoded["acceptance_id"])
        if key in seen:
            raise MigrationError("transfer recovery performance acceptance is duplicated")
        seen.add(key)


def _validate_pilot_release_tables(tables, workspace_key):
    """Validate release decisions, attestations, and exception history."""
    from ..pilot_release import (
        PilotReleaseError, _bounded_json, _canonical,
        _evidence_references, _list_of_safe_items, _scope, validate_checklist,
    )

    decisions = {}
    request_ids = set()
    for row in tables["pilot_release_decision"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["pilot_release_decision"]}
        if (not isinstance(decoded["id"], int) or decoded["id"] <= 0
                or not isinstance(decoded["decision_id"], str) or not re.fullmatch(r"prel_[a-f0-9]{32}\Z", decoded["decision_id"])
                or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["revision"], int) or isinstance(decoded["revision"], bool) or decoded["revision"] < 1
                or not isinstance(decoded["state"], str) or decoded["state"] not in {"prepared", "approved", "rejected", "rolled_back", "withdrawn"}
                or not isinstance(decoded["checklist_fingerprint"], str) or not re.fullmatch(r"[a-f0-9]{64}\Z", decoded["checklist_fingerprint"])
                or not isinstance(decoded["checklist"], str) or len(decoded["checklist"]) > 300000
                or not isinstance(decoded["scope"], str) or len(decoded["scope"]) > 10000
                or not isinstance(decoded["evidence_references"], str) or len(decoded["evidence_references"]) > 30000
                or not isinstance(decoded["risks"], str) or len(decoded["risks"]) > 30000
                or not isinstance(decoded["rollback_criteria"], str) or len(decoded["rollback_criteria"]) > 10000
                or not isinstance(decoded["actor_ref"], str) or not decoded["actor_ref"] or len(decoded["actor_ref"]) > 256
                or not isinstance(decoded["actor_role"], str) or decoded["actor_role"] not in {"compliance", "product", "operations"}
                or not isinstance(decoded["reason"], str) or not decoded["reason"] or len(decoded["reason"]) > 2048
                or not isinstance(decoded["environment"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["environment"])
                or decoded["external_write_stop"] not in (0, 1)
                or (decoded["recovery_evidence"] is not None and (not isinstance(decoded["recovery_evidence"], str) or len(decoded["recovery_evidence"]) > 20000))
                or not isinstance(decoded["correlation_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["correlation_id"])
                or not isinstance(decoded["request_id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["request_id"])
                or not _valid_zoned_timestamp(decoded["created_at"])):
            raise MigrationError("transfer pilot release decision is invalid")
        try:
            checklist = json.loads(decoded["checklist"])
            normalized = validate_checklist(checklist, workspace_key)
            scope = _scope(json.loads(decoded["scope"]), workspace_key)
            evidence = json.loads(decoded["evidence_references"])
            risks = json.loads(decoded["risks"])
            rollback = json.loads(decoded["rollback_criteria"])
            _evidence_references(evidence)
            _list_of_safe_items(risks, "risks")
            _list_of_safe_items(rollback, "rollback criteria")
        except (TypeError, ValueError, UnicodeError, PilotReleaseError) as exc:
            raise MigrationError("transfer pilot release decision payload is invalid") from exc
        basis_fingerprint = hashlib.sha256(_canonical({
            "checklist": normalized, "scope": scope, "evidence_references": evidence,
            "risks": risks, "rollback_criteria": rollback,
        }).encode()).hexdigest()
        if normalized["fingerprint"] != decoded["checklist_fingerprint"]:
            raise MigrationError("transfer pilot release decision checklist integrity is invalid")
        key = (decoded["decision_id"], decoded["revision"])
        if key in decisions:
            raise MigrationError("transfer pilot release decision is duplicated")
        if decoded["request_id"] in request_ids:
            raise MigrationError("transfer pilot release decision request is duplicated")
        request_ids.add(decoded["request_id"])
        decisions[key] = decoded

    by_decision = {}
    for row in decisions.values():
        by_decision.setdefault(row["decision_id"], []).append(row)
    for decision_id, history in by_decision.items():
        history.sort(key=lambda item: item["revision"])
        if [item["revision"] for item in history] != list(range(1, len(history) + 1)):
            raise MigrationError("transfer pilot release decision revisions are not contiguous")
        root = history[0]
        if root["state"] != "prepared" or root["reason"] != "prepare":
            raise MigrationError("transfer pilot release decision root is invalid")
        expected_decision_id = "prel_" + hashlib.sha256(_canonical({
            "basis": hashlib.sha256(_canonical({
                "checklist": json.loads(root["checklist"]),
                "scope": json.loads(root["scope"]),
                "evidence_references": json.loads(root["evidence_references"]),
                "risks": json.loads(root["risks"]),
                "rollback_criteria": json.loads(root["rollback_criteria"]),
            }).encode()).hexdigest(),
            "request_id": root["request_id"],
        }).encode()).hexdigest()[:32]
        if decision_id != expected_decision_id:
            raise MigrationError("transfer pilot release decision identifier is invalid")
        immutable_fields = ("checklist_fingerprint", "checklist", "scope", "evidence_references",
                            "risks", "rollback_criteria", "environment")
        previous = None
        for item in history:
            if any(item[field] != root[field] for field in immutable_fields):
                raise MigrationError("transfer pilot release decision history changed its evidence")
            if previous is not None:
                allowed = {
                    "prepared": {"approved", "rejected"},
                    "approved": {"rolled_back", "withdrawn"},
                    "rejected": set(), "rolled_back": set(), "withdrawn": set(),
                }
                if item["state"] not in allowed[previous["state"]]:
                    raise MigrationError("transfer pilot release decision transition is invalid")
            if item["state"] == "approved" and (item["actor_role"] != "operations"
                                                  or item["reason"] != "approve"
                                                  or item["external_write_stop"] != 0
                                                  or item["recovery_evidence"] is not None):
                raise MigrationError("transfer pilot release approval is invalid")
            if item["state"] in {"rolled_back", "withdrawn"}:
                if item["actor_role"] != "operations" or item["external_write_stop"] != 1:
                    raise MigrationError("transfer pilot release rollback binding is invalid")
                try:
                    recovery = json.loads(item["recovery_evidence"])
                    _bounded_json(recovery, "recovery evidence", 20000)
                except (TypeError, ValueError, UnicodeError, PilotReleaseError) as exc:
                    raise MigrationError("transfer pilot release recovery evidence is invalid") from exc
            elif item["external_write_stop"] != 0 or item["recovery_evidence"] is not None:
                raise MigrationError("transfer pilot release external-write state is invalid")
            previous = item

    latest_by_decision = {}
    for key, row in decisions.items():
        decision_id, revision = key
        latest_by_decision[decision_id] = max(latest_by_decision.get(decision_id, 0), revision)

    attestation_keys = set()
    attestation_ids = set()
    attestation_roles_by_decision = {}
    for row in tables["pilot_release_attestation"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["pilot_release_attestation"]}
        if (not isinstance(decoded["id"], int) or decoded["id"] <= 0
                or not isinstance(decoded["attestation_id"], str) or not re.fullmatch(r"patt_[a-f0-9]{32}\Z", decoded["attestation_id"])
                or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["decision_id"], str) or decoded["decision_id"] not in latest_by_decision
                or not isinstance(decoded["role"], str) or decoded["role"] not in {"compliance", "product", "operations"}
                or not isinstance(decoded["actor_ref"], str) or not decoded["actor_ref"] or len(decoded["actor_ref"]) > 256
                or not isinstance(decoded["rationale"], str) or not decoded["rationale"] or len(decoded["rationale"]) > 2048
                or not re.fullmatch(r"[a-f0-9]{64}\Z", decoded["fingerprint"])
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["correlation_id"])
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["request_id"])
                or not _valid_zoned_timestamp(decoded["created_at"])):
            raise MigrationError("transfer pilot release attestation is invalid")
        key = (decoded["decision_id"], decoded["role"])
        if key in attestation_keys or decoded["attestation_id"] in attestation_ids:
            raise MigrationError("transfer pilot release attestation is duplicated")
        attestation_keys.add(key)
        attestation_ids.add(decoded["attestation_id"])
        root = by_decision[decoded["decision_id"]][0]
        expected_fingerprint = hashlib.sha256(_canonical({
            "decision_id": decoded["decision_id"], "role": decoded["role"],
            "actor_ref": decoded["actor_ref"], "rationale": decoded["rationale"],
            "checklist_fingerprint": root["checklist_fingerprint"],
        }).encode()).hexdigest()
        if decoded["fingerprint"] != expected_fingerprint or decoded["attestation_id"] != "patt_" + expected_fingerprint[:32]:
            raise MigrationError("transfer pilot release attestation integrity is invalid")
        roles = attestation_roles_by_decision.setdefault(decoded["decision_id"], [])
        if decoded["role"] != ("compliance", "product", "operations")[len(roles)]:
            raise MigrationError("transfer pilot release attestation order is invalid")
        roles.append(decoded["role"])

    for decision_id, history in by_decision.items():
        if history[-1]["state"] == "approved" and set(attestation_roles_by_decision.get(decision_id, ())) != {"compliance", "product", "operations"}:
            raise MigrationError("transfer pilot release approval attestations are incomplete")

    exception_keys = set()
    exception_ids = set()
    for row in tables["pilot_release_exception"]:
        decoded = {column: _decode(row[column]) for column in TRANSFER_COLUMNS["pilot_release_exception"]}
        if (not isinstance(decoded["id"], int) or decoded["id"] <= 0
                or not isinstance(decoded["exception_id"], str) or not re.fullmatch(r"pex_[a-f0-9]{32}\Z", decoded["exception_id"])
                or decoded["workspace_key"] != workspace_key
                or not isinstance(decoded["decision_id"], str) or decoded["decision_id"] not in latest_by_decision
                or not isinstance(decoded["blocker_code"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["blocker_code"])
                or not isinstance(decoded["owner_ref"], str) or not decoded["owner_ref"] or len(decoded["owner_ref"]) > 256
                or not isinstance(decoded["owner_role"], str) or decoded["owner_role"] not in {"compliance", "product", "operations"}
                or not all(isinstance(decoded[key], str) and decoded[key] for key in
                           ("rationale", "compensating_control", "risk_treatment", "rollback_criteria"))
                or any(len(decoded[key]) > 2048 for key in ("rationale", "compensating_control", "risk_treatment", "rollback_criteria"))
                or not _valid_zoned_timestamp(decoded["expires_at"])
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["correlation_id"])
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", decoded["request_id"])
                or not _valid_zoned_timestamp(decoded["created_at"])):
            raise MigrationError("transfer pilot release exception is invalid")
        key = (decoded["decision_id"], decoded["blocker_code"])
        if key in exception_keys or decoded["exception_id"] in exception_ids:
            raise MigrationError("transfer pilot release exception is duplicated")
        exception_keys.add(key)
        exception_ids.add(decoded["exception_id"])
        expected_exception_id = "pex_" + hashlib.sha256(_canonical({
            field: decoded[field] for field in (
                "blocker_code", "owner_ref", "owner_role", "rationale", "compensating_control",
                "risk_treatment", "expires_at", "rollback_criteria", "correlation_id",
            )
        }).encode()).hexdigest()[:32]
        if decoded["exception_id"] != expected_exception_id:
            raise MigrationError("transfer pilot release exception integrity is invalid")
        if not any(item["actor_ref"] == decoded["owner_ref"] and item["actor_role"] == decoded["owner_role"]
                   for item in by_decision[decoded["decision_id"]]) and not any(
                       item["actor_ref"] == decoded["owner_ref"] and item["role"] == decoded["owner_role"]
                       for item in (attestation for attestation in tables["pilot_release_attestation"]
                                    if _decode(attestation["decision_id"]) == decoded["decision_id"])):
            raise MigrationError("transfer pilot release exception owner is unbound")


def _encode(value):
    if isinstance(value, bytes):
        return {"__bytes__": base64.b64encode(value).decode("ascii")}
    return value


def _decode(value):
    if isinstance(value, dict) and set(value) == {"__bytes__"}:
        try:
            return base64.b64decode(value["__bytes__"], validate=True)
        except (ValueError, TypeError):
            raise MigrationError("transfer payload contains invalid binary data")
    return value


def export_sqlite(source_path, output_path, workspace_key=None):
    """Write an external mode-0600 JSON snapshot without changing the source DB."""
    source_path = Path(source_path)
    output_path = Path(output_path)
    if not source_path.is_absolute() or not source_path.is_file() or source_path.is_symlink():
        raise MigrationError("SQLite source database is unavailable")
    if not output_path.is_absolute() or output_path.resolve() == source_path.resolve():
        raise MigrationError("transfer snapshot must be a separate absolute path")
    if stat.S_IMODE(source_path.stat().st_mode) & 0o077:
        raise MigrationError("SQLite source database permissions are unsafe")
    if not schema_ready(lambda: sqlite3.connect(source_path), "sqlite"):
        raise MigrationError("SQLite source schema is not ready")
    with closing(sqlite3.connect(source_path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        default_identity = db.execute("SELECT key FROM workspace_identity WHERE singleton = 1").fetchone()
        if not default_identity:
            raise MigrationError("transfer workspace identity is invalid")
        selected_workspace = workspace_key or default_identity["key"]
        if not isinstance(selected_workspace, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", selected_workspace):
            raise MigrationError("transfer workspace identity is invalid")
        tables = {}
        workspace_tables = {"source", "catalog_revision", "pilot_observation", "assessment_revision", "artifact",
                            "retention_run", "retention_event", "recovery_drill", "workspace_membership", "membership_audit", "durable_job", "durable_job_audit", "durable_job_retry", "processing_alert", "jira_integration_revision", "jira_integration_audit", "jira_mapping_revision", "jira_preview_snapshot", "jira_creation_intent", "jira_dispatch_attempt", "jira_dispatch_outcome", "jira_dispatch_audit", "jira_reconciliation_evidence", "jira_reconciliation_decision", "scenario_manifest", "scenario_run", "security_acceptance_manifest", "security_acceptance_result", "recovery_performance_acceptance", "pilot_release_decision", "pilot_release_attestation", "pilot_release_exception"}
        for table in TRANSFER_TABLES:
            if table == "workspace_identity":
                rows = [{"singleton": 1, "key": selected_workspace}]
            elif table == "supplied_source_link":
                rows = db.execute(
                    "SELECT l.* FROM supplied_source_link AS l JOIN source AS s ON s.id = l.source_id WHERE s.workspace_key = ? ORDER BY l.rowid",
                    (selected_workspace,),
                ).fetchall()
            elif table == "durable_job_stage":
                rows = db.execute(
                    "SELECT s.* FROM durable_job_stage AS s JOIN durable_job AS j ON j.job_id=s.job_id WHERE j.workspace_key=? ORDER BY s.rowid",
                    (selected_workspace,),
                ).fetchall()
            elif table in workspace_tables:
                rows = db.execute(f'SELECT * FROM "{table}" WHERE workspace_key = ? ORDER BY rowid', (selected_workspace,)).fetchall()
            else:
                rows = db.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            tables[table] = []
            for row in rows:
                # Normalize the serialized order so databases upgraded with
                # ownership columns appended remain portable.
                record = {key: _encode(row[key]) for key in DB_COLUMNS[table]}
                if table == "artifact":
                    record["object_bytes"] = None
                if table == "artifact":
                    scope = ArtifactScope(row["workspace_key"], row["artifact_type"], row["source_id"], row["assessment"], row["revision"], row["entity"])
                    try:
                        content = LocalArtifactStore(source_path.with_name("artifacts")).get(row["storage_key"], scope)
                        if len(content) != row["size"] or hashlib.sha256(content).hexdigest() != row["digest"]:
                            raise MigrationError("artifact object integrity is invalid")
                        record["object_bytes"] = _encode(content)
                    except Exception as exc:
                        if isinstance(exc, MigrationError):
                            raise
                        raise MigrationError("artifact object is unavailable") from exc
                tables[table].append(record)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"schema_version": CURRENT_SCHEMA_VERSION, "tables": tables}, ensure_ascii=False).encode("utf-8")
    temp_path = None
    try:
        fd, temp_name = tempfile.mkstemp(prefix=".transfer-", dir=output_path.parent)
        temp_path = Path(temp_name)
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "wb") as target:
            target.write(payload)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temp_path, output_path)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    return output_path


def import_snapshot(snapshot_path, connect, dialect="sqlite", object_store=None):
    """Import a validated snapshot into an already-migrated target transactionally."""
    snapshot_path = Path(snapshot_path)
    if not snapshot_path.is_absolute() or not snapshot_path.is_file() or snapshot_path.is_symlink() or stat.S_IMODE(snapshot_path.stat().st_mode) & 0o077:
        raise MigrationError("transfer snapshot permissions are unsafe")
    try:
        snapshot = json.loads(Path(snapshot_path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise MigrationError("transfer snapshot is invalid") from exc
    if not isinstance(snapshot, dict):
        raise MigrationError("transfer schema version is unsupported")
    if snapshot.get("schema_version") == CURRENT_SCHEMA_VERSION - 1:
        snapshot = dict(snapshot)
        snapshot["schema_version"] = CURRENT_SCHEMA_VERSION
        snapshot["tables"] = dict(snapshot.get("tables") or {})
        snapshot["tables"].setdefault("recovery_drill", [])
        snapshot["tables"].setdefault("workspace_membership", [])
        snapshot["tables"].setdefault("membership_audit", [])
        snapshot["tables"].setdefault("durable_job", [])
        snapshot["tables"].setdefault("durable_job_stage", [])
        snapshot["tables"].setdefault("durable_job_audit", [])
        snapshot["tables"].setdefault("durable_job_retry", [])
        snapshot["tables"].setdefault("processing_alert", [])
        snapshot["tables"].setdefault("jira_integration_revision", [])
        snapshot["tables"].setdefault("jira_integration_audit", [])
        snapshot["tables"].setdefault("jira_creation_intent", [])
        snapshot["tables"].setdefault("jira_dispatch_attempt", [])
        snapshot["tables"].setdefault("jira_dispatch_outcome", [])
        snapshot["tables"].setdefault("jira_dispatch_audit", [])
        snapshot["tables"].setdefault("jira_reconciliation_evidence", [])
        snapshot["tables"].setdefault("jira_reconciliation_decision", [])
        snapshot["tables"].setdefault("scenario_manifest", [])
        snapshot["tables"].setdefault("scenario_run", [])
        snapshot["tables"].setdefault("security_acceptance_manifest", [])
        snapshot["tables"].setdefault("security_acceptance_result", [])
        snapshot["tables"].setdefault("recovery_performance_acceptance", [])
        snapshot["tables"].setdefault("pilot_release_decision", [])
        snapshot["tables"].setdefault("pilot_release_attestation", [])
        snapshot["tables"].setdefault("pilot_release_exception", [])
    elif snapshot.get("schema_version") != CURRENT_SCHEMA_VERSION:
        raise MigrationError("transfer schema version is unsupported")
    tables = snapshot.get("tables")
    if not isinstance(tables, dict) or set(tables) != set(TRANSFER_TABLES):
        raise MigrationError("transfer tables are incomplete")
    if not schema_ready(connect, dialect):
        raise MigrationError("target schema is not ready")
    connection = connect()
    try:
        identity_rows = tables["workspace_identity"]
        if len(identity_rows) != 1:
            raise MigrationError("transfer workspace identity is invalid")
        target_identity = connection.execute("SELECT singleton, key FROM workspace_identity WHERE singleton = 1").fetchone()
        incoming_key = _decode(identity_rows[0]["key"])
        _backfill_legacy_ownership(tables, incoming_key)
        _validate_membership_tables(tables, incoming_key)
        _validate_job_tables(tables, incoming_key)
        _validate_jira_tables(tables, incoming_key)
        _validate_mapping_preview_tables(tables, incoming_key)
        _validate_dispatch_tables(tables, incoming_key)
        _validate_scenario_tables(tables, incoming_key)
        _validate_security_acceptance_tables(tables, incoming_key)
        _validate_recovery_performance_tables(tables, incoming_key)
        _validate_pilot_release_tables(tables, incoming_key)
        if target_identity and target_identity["key"] != incoming_key:
            populated = any(
                connection.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone()
                for table in TRANSFER_TABLES
                if table != "workspace_identity"
            )
            if populated:
                raise MigrationError("transfer workspace identity conflicts with existing data")
            connection.execute("UPDATE workspace_identity SET key = ? WHERE singleton = 1", (incoming_key,))
        for table in TRANSFER_TABLES:
            rows = tables[table]
            if not isinstance(rows, list):
                raise MigrationError("transfer table rows are invalid")
            for row in rows:
                if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS[table]:
                    raise MigrationError("transfer row is invalid")
                columns = tuple(row)
                if any(not isinstance(column, str) or not column.replace("_", "").isalnum() for column in columns):
                    raise MigrationError("transfer column is invalid")
                decoded = {column: _decode(row[column]) for column in columns}
                if table in {"source", "catalog_revision", "pilot_observation"} and decoded.get("workspace_key") is None:
                    decoded["workspace_key"] = incoming_key
                if table in {"source", "assessment_revision", "catalog_revision", "pilot_observation", "artifact", "retention_run", "retention_event", "recovery_drill", "workspace_membership", "membership_audit", "durable_job", "durable_job_audit", "durable_job_retry", "processing_alert", "jira_integration_revision", "jira_integration_audit", "jira_mapping_revision", "jira_preview_snapshot", "jira_creation_intent", "jira_dispatch_attempt", "jira_dispatch_outcome", "jira_dispatch_audit", "jira_reconciliation_evidence", "jira_reconciliation_decision", "scenario_manifest", "scenario_run", "security_acceptance_manifest", "security_acceptance_result", "recovery_performance_acceptance", "pilot_release_decision", "pilot_release_attestation", "pilot_release_exception"} and decoded.get("workspace_key") != incoming_key:
                    raise MigrationError("transfer workspace ownership is invalid")
                if table == "artifact":
                    if object_store is None or not isinstance(decoded["object_bytes"], bytes):
                        raise MigrationError("artifact object store is required")
                    try:
                        scope = ArtifactScope(decoded["workspace_key"], decoded["artifact_type"], decoded["source_id"], decoded["assessment"], decoded["revision"], decoded["entity"])
                        if decoded["storage_key"] != artifact_key(scope, decoded["digest"]):
                            raise MigrationError("transfer artifact key is invalid")
                    except (MigrationError, TypeError, ValueError) as exc:
                        if isinstance(exc, MigrationError):
                            raise
                        raise MigrationError("transfer artifact scope is invalid") from exc
                    if (not isinstance(decoded["digest"], str)
                            or not isinstance(decoded["size"], int) or decoded["size"] < 0
                            or len(decoded["digest"]) != 64
                            or hashlib.sha256(decoded["object_bytes"]).hexdigest() != decoded["digest"]
                            or len(decoded["object_bytes"]) != decoded["size"]
                            or not isinstance(decoded["media_type"], str) or not decoded["media_type"]):
                        raise MigrationError("transfer artifact integrity is invalid")
                    try:
                        provenance = json.loads(decoded["provenance"])
                    except (TypeError, ValueError, UnicodeError) as exc:
                        raise MigrationError("transfer provenance is invalid") from exc
                    if not isinstance(provenance, dict):
                        raise MigrationError("transfer provenance is invalid")
                    decoded["object_version"] = object_store.put(
                        decoded["storage_key"], decoded["object_bytes"], decoded["media_type"],
                        {"workspace-key": scope.workspace_key, "artifact-type": scope.artifact_type},
                    )
                if table in {"assessment_revision", "catalog_revision"}:
                    try:
                        json.loads(decoded["payload"])
                    except (TypeError, ValueError, UnicodeError) as exc:
                        raise MigrationError("transfer JSON payload is invalid") from exc
                if table == "assessment_revision":
                    safe_version = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
                    safe_code = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
                    if (decoded["validation_state"] is not None
                            and decoded["validation_state"] not in {"not_run", "valid", "blocked"}):
                        raise MigrationError("transfer assessment validation state is invalid")
                    if (decoded["blocker_code"] is not None
                            and (not isinstance(decoded["blocker_code"], str) or not safe_code.fullmatch(decoded["blocker_code"]))):
                        raise MigrationError("transfer assessment blocker is invalid")
                    if any(value is not None and (not isinstance(value, str) or not safe_version.fullmatch(value))
                           for value in (decoded["parser_version"], decoded["model_version"],
                                         decoded["template_version"], decoded["configuration_version"])):
                        raise MigrationError("transfer assessment provenance is invalid")
                    if (decoded["parse_result_id"] is not None
                            and (not isinstance(decoded["parse_result_id"], str)
                                 or not re.fullmatch(r"parse_[a-f0-9]{32}", decoded["parse_result_id"]))):
                        raise MigrationError("transfer assessment parse-result pin is invalid")
                    if (decoded["anchor_digest"] is not None
                            and (not isinstance(decoded["anchor_digest"], str)
                                 or not re.fullmatch(r"[a-f0-9]{64}", decoded["anchor_digest"]))):
                        raise MigrationError("transfer assessment anchor digest is invalid")
                if table == "source" and (not isinstance(decoded["raw"], bytes) or not isinstance(decoded["digest"], str) or len(decoded["digest"]) != 64 or hashlib.sha256(decoded["raw"]).hexdigest() != decoded["digest"]):
                    raise MigrationError("transfer source evidence is invalid")
                if table == "source":
                    if decoded["parse_result_id"] is not None and (
                            not isinstance(decoded["parse_result_id"], str)
                            or not re.fullmatch(r"parse_[a-f0-9]{32}", decoded["parse_result_id"])
                            or not isinstance(decoded["parse_result_digest"], str)
                            or not re.fullmatch(r"[a-f0-9]{64}", decoded["parse_result_digest"])
                            or not isinstance(decoded["parser_version"], str)
                            or not isinstance(decoded["configuration_version"], str)):
                        raise MigrationError("transfer parse-result provenance is invalid")
                    if decoded["parse_result_id"] is not None:
                        if not isinstance(decoded["body_text"], str):
                            raise MigrationError("transfer parsed evidence is invalid")
                        expected_parse_digest = hashlib.sha256(decoded["body_text"].encode("utf-8")).hexdigest()
                        if decoded["parse_result_digest"] != expected_parse_digest:
                            raise MigrationError("transfer parse-result digest is invalid")
                        identity_material = json.dumps({
                            "source_digest": decoded["digest"],
                            "source_version": decoded["version"],
                            "parse_digest": expected_parse_digest,
                            "parse_status": decoded["parse_status"],
                            "parser_version": decoded["parser_version"],
                            "configuration_version": decoded["configuration_version"],
                        }, sort_keys=True, separators=(",", ":")).encode("utf-8")
                        expected_parse_id = f"parse_{hashlib.sha256(identity_material).hexdigest()[:32]}"
                        if decoded["parse_result_id"] != expected_parse_id:
                            raise MigrationError("transfer parse-result identity is invalid")
                db_columns = DB_COLUMNS[table]
                placeholders = ", ".join("?" for _ in db_columns)
                quoted = ", ".join(f'"{column}"' for column in db_columns)
                statement = f'INSERT OR IGNORE INTO "{table}" ({quoted}) VALUES ({placeholders})'
                cursor = connection.execute(statement, tuple(decoded[column] for column in db_columns))
                if cursor.rowcount == 0:
                    key_columns = PRIMARY_KEYS[table]
                    key_where = " AND ".join(f'"{column}" = ?' for column in key_columns)
                    existing = connection.execute(
                        f'SELECT {quoted} FROM "{table}" WHERE {key_where}',
                        tuple(decoded[column] for column in key_columns),
                    ).fetchone()
                    if not existing or any(existing[column] != decoded[column] for column in db_columns):
                        raise MigrationError("transfer conflicts with existing data")
        if dialect == "postgres":
            for table in ("source", "pilot_observation", "artifact", "retention_run", "retention_event", "recovery_drill", "workspace_membership", "membership_audit", "durable_job_audit", "jira_integration_revision", "jira_integration_audit", "jira_mapping_revision", "jira_preview_snapshot", "jira_creation_intent", "jira_dispatch_attempt", "jira_dispatch_outcome", "jira_dispatch_audit", "jira_reconciliation_evidence", "jira_reconciliation_decision", "scenario_manifest", "scenario_run", "security_acceptance_manifest", "security_acceptance_result", "recovery_performance_acceptance", "pilot_release_decision", "pilot_release_attestation", "pilot_release_exception"):
                connection.execute(
                    "SELECT setval(pg_get_serial_sequence(?, 'id'), COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM " + table,
                    (table,),
                )
        commit = getattr(connection, "commit", None)
        if commit:
            commit()
    except Exception as exc:
        rollback = getattr(connection, "rollback", None)
        if rollback:
            rollback()
        if isinstance(exc, MigrationError):
            raise
        raise MigrationError("transfer import failed") from exc
    finally:
        close = getattr(connection, "close", None)
        if close:
            close()
