"""Versioned transactional schema migrations for local and managed databases."""

from contextlib import closing
from dataclasses import dataclass
import re


CURRENT_SCHEMA_VERSION = 17
REQUIRED_TABLES = frozenset({
    "schema_migrations", "source", "supplied_source_link", "workspace_identity",
    "assessment_revision", "catalog_revision", "pilot_observation", "artifact",
    "retention_run", "retention_event", "recovery_drill", "workspace_membership", "membership_audit",
    "durable_job", "durable_job_stage", "durable_job_audit", "durable_job_retry", "processing_alert",
    "jira_integration_revision", "jira_integration_audit", "jira_mapping_revision", "jira_preview_snapshot",
    "jira_creation_intent", "jira_dispatch_attempt", "jira_dispatch_outcome", "jira_dispatch_audit",
    "jira_reconciliation_evidence", "jira_reconciliation_decision",
    "scenario_manifest", "scenario_run", "security_acceptance_manifest", "security_acceptance_result",
    "recovery_performance_acceptance", "pilot_release_decision", "pilot_release_attestation", "pilot_release_exception",
})
REQUIRED_COLUMNS = {
    "schema_migrations": {"version", "name", "applied_at"},
    "source": {"id", "workspace_key", "publisher", "source_url", "final_url", "version", "content_type", "digest", "raw", "title", "reference", "publication_date", "body_text", "parse_status", "parse_result_id", "parse_result_digest", "parser_version", "configuration_version", "blocker_code", "imported_at"},
    "supplied_source_link": {"source_id", "url"},
    "workspace_identity": {"singleton", "key"},
    "assessment_revision": {"assessment", "revision", "payload", "actor", "event", "created", "workspace_key", "idempotency_key", "validation_state", "blocker_code", "parser_version", "model_version", "template_version", "configuration_version", "job_id", "run_id", "parse_result_id", "anchor_digest"},
    "catalog_revision": {"kind", "id", "version", "workspace_key", "payload", "original", "actor", "created"},
    "pilot_observation": {"id", "workspace_key", "benchmark", "segment", "issuer", "quality", "track", "metric", "blocker", "actor", "recorded_at"},
    "artifact": {"id", "workspace_key", "artifact_type", "storage_key", "object_version", "digest", "size", "media_type", "provenance", "source_id", "assessment", "revision", "entity", "created_at"},
    "retention_run": {"id", "workspace_key", "policy", "started_at", "completed_at", "status", "evaluated", "purged", "protected", "deferred", "retained"},
    "retention_event": {"id", "run_id", "workspace_key", "artifact_id", "action", "reason", "storage_key", "digest", "object_version", "created_at"},
    "recovery_drill": {"id", "workspace_key", "backup_id", "operator_action", "started_at", "completed_at", "status", "rpo_seconds", "rto_seconds", "integrity", "failure_code"},
    "workspace_membership": {"id", "workspace_key", "identity_ref", "issuer", "role", "grants", "active", "version", "previous_id", "created_at", "updated_at", "actor_ref", "reason"},
    "membership_audit": {"id", "workspace_key", "membership_id", "identity_ref", "issuer", "action", "actor_ref", "reason", "request_id", "created_at"},
    "durable_job": {"job_id", "workspace_key", "run_id", "parent_job_id", "idempotency_key", "request_fingerprint", "envelope", "entity", "stage", "source_id", "source_version", "source_digest", "parse_result_id", "assessment", "assessment_revision", "profile_snapshot", "baseline_snapshot", "parser_version", "model_version", "template_version", "configuration_version", "validation_state", "blocker_code", "status", "current_stage", "progress", "retry_count", "max_retries", "created_at", "queued_at", "started_at", "completed_at", "failure_code", "outcome_code", "next_action", "lease_owner", "lease_expires_at", "correlation_id"},
    "durable_job_stage": {"job_id", "stage", "run_id", "ordinal", "status", "progress", "attempts", "retry_count", "created_at", "started_at", "completed_at", "failure_code", "outcome_code", "result_revision", "lease_owner", "lease_expires_at", "idempotency_key"},
    "durable_job_audit": {"id", "workspace_key", "job_id", "run_id", "stage", "event", "idempotency_key", "progress", "code", "created_at"},
    "durable_job_retry": {"workspace_key", "request_key", "request_fingerprint", "prior_job_id", "result_job_id", "stage", "mode", "created_at"},
    "processing_alert": {"workspace_key", "alert_key", "severity", "component", "metric", "observed_value", "threshold", "runbook_ref", "correlation_id", "first_seen_at", "last_seen_at", "occurrences"},
    "jira_integration_revision": {"id", "workspace_key", "revision", "site", "project_key", "project_id", "issue_type", "issue_type_id", "secret_reference", "credential_version", "validation_state", "enabled", "validated_at", "diagnostics", "actor_ref", "created_at"},
    "jira_integration_audit": {"id", "workspace_key", "integration_revision_id", "action", "outcome", "code", "actor_ref", "request_id", "created_at"},
    "jira_mapping_revision": {"id", "workspace_key", "revision", "mapping", "required_fields", "source", "actor_ref", "request_id", "created_at"},
    "jira_preview_snapshot": {"id", "workspace_key", "snapshot_id", "target_revision", "mapping_revision", "assessment", "assessment_revision", "story_pins", "payload", "diagnostics", "eligible", "actor_ref", "request_id", "membership_version", "created_at"},
    "jira_creation_intent": {"id", "intent_id", "workspace_key", "snapshot_id", "target_revision", "site", "project_key", "project_id", "issue_type", "issue_type_id", "mapping_revision", "assessment", "assessment_revision", "story_id", "story_revision", "story_digest", "marker", "compliance_approval_revision", "product_approval_revision", "membership_version", "actor_ref", "created_at"},
    "jira_dispatch_attempt": {"id", "attempt_id", "intent_id", "workspace_key", "idempotency_key", "request_fingerprint", "request_id", "actor_ref", "attempt_number", "created_at"},
    "jira_dispatch_outcome": {"id", "attempt_id", "workspace_key", "status", "issue_key", "issue_url", "failure_code", "created_at"},
    "jira_dispatch_audit": {"id", "workspace_key", "intent_id", "attempt_id", "story_id", "event", "code", "request_id", "created_at"},
    "jira_reconciliation_evidence": {"id", "evidence_id", "workspace_key", "intent_id", "attempt_id", "status", "evidence_code", "issue_key", "issue_url", "actor_ref", "request_id", "created_at"},
    "jira_reconciliation_decision": {"id", "decision_id", "workspace_key", "intent_id", "attempt_id", "decision", "rationale", "actor_ref", "request_id", "created_at"},
    "scenario_manifest": {"id", "manifest_id", "workspace_key", "version", "digest", "manifest", "actor_ref", "request_id", "created_at"},
    "scenario_run": {"id", "run_id", "manifest_id", "manifest_version", "workspace_key", "scenario_id", "scenario_fingerprint", "assessment", "assessment_revision", "source_id", "status", "expected_outcome", "observed_outcome", "blocker_code", "trace", "actor_ref", "request_id", "created_at"},
    "security_acceptance_manifest": {"id", "manifest_id", "workspace_key", "version", "digest", "evidence_mode", "scope", "manifest", "actor_ref", "request_id", "created_at"},
    "security_acceptance_result": {"id", "result_id", "manifest_id", "manifest_version", "workspace_key", "test_id", "control_code", "category", "mandatory", "expected_outcome", "outcome", "evidence_source", "correlation_id", "actor_ref", "timestamp", "audit_code", "audit_recorded", "disclosed", "owner", "next_action", "result_fingerprint", "result", "created_at"},
    "recovery_performance_acceptance": {"id", "acceptance_id", "workspace_key", "recovery_source", "performance_source", "status", "recovery", "performance", "comparison", "owner", "remediation", "correlation_id", "fingerprint", "actor_ref", "request_id", "created_at"},
    "pilot_release_decision": {"id", "decision_id", "workspace_key", "revision", "state", "checklist_fingerprint", "checklist", "scope", "evidence_references", "risks", "rollback_criteria", "actor_ref", "actor_role", "reason", "environment", "external_write_stop", "recovery_evidence", "correlation_id", "request_id", "created_at"},
    "pilot_release_attestation": {"id", "attestation_id", "decision_id", "workspace_key", "role", "actor_ref", "rationale", "fingerprint", "correlation_id", "request_id", "created_at"},
    "pilot_release_exception": {"id", "exception_id", "decision_id", "workspace_key", "blocker_code", "owner_ref", "owner_role", "rationale", "compensating_control", "risk_treatment", "expires_at", "rollback_criteria", "correlation_id", "request_id", "created_at"},
}
REQUIRED_INDEXES = {
    "source": {"source_final_url_idx", "source_workspace_idx", "source_parse_result_idx"},
    "assessment_revision": {"assessment_created_idx", "assessment_provenance_idx"},
    "catalog_revision": {"catalog_kind_id_idx", "catalog_workspace_idx"},
    "pilot_observation": {"pilot_workspace_idx"},
    "artifact": {"artifact_scope_idx", "artifact_pin_idx"},
    "retention_run": {"retention_run_workspace_idx"},
    "retention_event": {"retention_event_artifact_idx"},
    "recovery_drill": {"recovery_drill_workspace_idx"},
    "workspace_membership": {"workspace_membership_identity_idx", "workspace_membership_active_idx"},
    "membership_audit": {"membership_audit_identity_idx"},
    "durable_job": {"durable_job_workspace_idx", "durable_job_idempotency_idx", "durable_job_lease_idx", "durable_job_parse_result_idx"},
    "durable_job_stage": {"durable_job_stage_lease_idx", "durable_job_stage_status_idx"},
    "durable_job_audit": {"durable_job_audit_job_idx", "durable_job_audit_idempotency_idx"},
    "durable_job_retry": {"durable_job_retry_request_idx", "durable_job_retry_prior_idx"},
    "processing_alert": {"processing_alert_workspace_idx", "processing_alert_dedupe_idx"},
    "jira_integration_revision": {"jira_integration_revision_workspace_idx"},
    "jira_integration_audit": {"jira_integration_audit_workspace_idx"},
    "jira_mapping_revision": {"jira_mapping_revision_workspace_idx"},
    "jira_preview_snapshot": {"jira_preview_snapshot_workspace_idx", "jira_preview_snapshot_key_idx"},
    "jira_creation_intent": {"jira_creation_intent_workspace_idx", "jira_creation_intent_story_idx", "jira_creation_intent_key_idx"},
    "jira_dispatch_attempt": {"jira_dispatch_attempt_workspace_idx", "jira_dispatch_attempt_key_idx", "jira_dispatch_attempt_intent_idx"},
    "jira_dispatch_outcome": {"jira_dispatch_outcome_attempt_idx"},
    "jira_dispatch_audit": {"jira_dispatch_audit_workspace_idx", "jira_dispatch_audit_intent_idx"},
    "jira_reconciliation_evidence": {"jira_reconciliation_evidence_attempt_idx", "jira_reconciliation_evidence_workspace_idx"},
    "jira_reconciliation_decision": {"jira_reconciliation_decision_attempt_idx", "jira_reconciliation_decision_workspace_idx"},
    "scenario_manifest": {"scenario_manifest_workspace_idx", "scenario_manifest_identity_idx"},
    "scenario_run": {"scenario_run_workspace_idx", "scenario_run_manifest_idx", "scenario_run_identity_idx"},
    "security_acceptance_manifest": {"security_acceptance_manifest_workspace_idx", "security_acceptance_manifest_identity_idx"},
    "security_acceptance_result": {"security_acceptance_result_workspace_idx", "security_acceptance_result_manifest_idx", "security_acceptance_result_identity_idx"},
    "recovery_performance_acceptance": {"recovery_performance_acceptance_workspace_idx", "recovery_performance_acceptance_identity_idx"},
    "pilot_release_decision": {"pilot_release_decision_workspace_idx", "pilot_release_decision_identity_idx", "pilot_release_decision_request_idx"},
    "pilot_release_attestation": {"pilot_release_attestation_decision_idx", "pilot_release_attestation_identity_idx"},
    "pilot_release_exception": {"pilot_release_exception_decision_idx", "pilot_release_exception_identity_idx"},
}


class MigrationError(RuntimeError):
    """The database cannot be safely migrated or validated."""

    code = "MIGRATION_FAILED"


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


SQLITE_MIGRATION = Migration(
    1,
    "initial_transactional_schema",
    (
        """CREATE TABLE IF NOT EXISTS source (
            id INTEGER PRIMARY KEY,
            publisher TEXT NOT NULL,
            source_url TEXT NOT NULL,
            final_url TEXT NOT NULL,
            version INTEGER NOT NULL,
            content_type TEXT NOT NULL,
            digest TEXT NOT NULL UNIQUE,
            raw BLOB NOT NULL,
            title TEXT,
            reference TEXT,
            publication_date TEXT,
            body_text TEXT NOT NULL,
            parse_status TEXT NOT NULL,
            imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (final_url, version)
        )""",
        """CREATE TABLE IF NOT EXISTS supplied_source_link (
            source_id INTEGER NOT NULL REFERENCES source(id),
            url TEXT NOT NULL,
            PRIMARY KEY (source_id, url)
        )""",
        """CREATE TABLE IF NOT EXISTS workspace_identity (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            key TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS assessment_revision (
            assessment INTEGER NOT NULL,
            revision INTEGER NOT NULL,
            payload TEXT NOT NULL,
            actor TEXT NOT NULL,
            event TEXT NOT NULL,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (assessment, revision)
        )""",
        """CREATE TABLE IF NOT EXISTS catalog_revision (
            kind TEXT NOT NULL CHECK (kind IN ('profile', 'baseline')),
            id INTEGER NOT NULL,
            version INTEGER NOT NULL,
            payload TEXT NOT NULL,
            original BLOB,
            actor TEXT NOT NULL,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (kind, id, version)
        )""",
        """CREATE TABLE IF NOT EXISTS pilot_observation (
            id INTEGER PRIMARY KEY,
            benchmark TEXT NOT NULL,
            segment TEXT NOT NULL,
            issuer TEXT NOT NULL,
            quality TEXT NOT NULL,
            track TEXT NOT NULL,
            metric TEXT NOT NULL,
            blocker TEXT NOT NULL,
            numerator INTEGER,
            denominator INTEGER,
            manual_seconds REAL,
            assisted_seconds REAL,
            source_pages INTEGER,
            baseline_pages INTEGER,
            actor TEXT NOT NULL,
            recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (benchmark, segment, issuer, quality, track, metric, blocker)
        )""",
        "CREATE INDEX IF NOT EXISTS source_final_url_idx ON source(final_url)",
        "CREATE INDEX IF NOT EXISTS assessment_created_idx ON assessment_revision(created)",
        "CREATE INDEX IF NOT EXISTS catalog_kind_id_idx ON catalog_revision(kind, id)",
    ),
)


SQLITE_ARTIFACT_MIGRATION = Migration(
    2,
    "protected_artifact_metadata",
    (
        """CREATE TABLE IF NOT EXISTS artifact (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            artifact_type TEXT NOT NULL,
            storage_key TEXT NOT NULL UNIQUE,
            object_version TEXT,
            digest TEXT NOT NULL,
            size INTEGER NOT NULL CHECK (size >= 0),
            media_type TEXT NOT NULL,
            provenance TEXT NOT NULL,
            source_id INTEGER REFERENCES source(id),
            assessment INTEGER,
            revision INTEGER,
            entity TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS artifact_scope_idx ON artifact(workspace_key, artifact_type)",
        "CREATE INDEX IF NOT EXISTS artifact_pin_idx ON artifact(source_id, assessment, revision)",
    ),
)


def _postgresize(migration):
    return Migration(
        migration.version,
        migration.name,
        tuple(statement.replace("BLOB", "BYTEA").replace(
            "imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP", "imported_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP"
        ).replace(
            "created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP", "created TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP"
        ).replace(
            "recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP", "recorded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP"
        ).replace(
            "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP", "created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP"
        ).replace(
            "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP", "updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP"
        ).replace(
            "id INTEGER PRIMARY KEY,", "id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,"
        ).replace(
            "id INTEGER PRIMARY KEY\n", "id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY\n"
        ) for statement in migration.statements),
    )


POSTGRES_MIGRATION = _postgresize(SQLITE_MIGRATION)
POSTGRES_ARTIFACT_MIGRATION = _postgresize(SQLITE_ARTIFACT_MIGRATION)


SQLITE_RETENTION_MIGRATION = Migration(
    3,
    "retention_runs_and_events",
    (
        "ALTER TABLE assessment_revision ADD COLUMN workspace_key TEXT",
        """CREATE TABLE IF NOT EXISTS retention_run (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            policy TEXT NOT NULL,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT,
            status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
            evaluated INTEGER NOT NULL DEFAULT 0 CHECK (evaluated >= 0),
            purged INTEGER NOT NULL DEFAULT 0 CHECK (purged >= 0),
            protected INTEGER NOT NULL DEFAULT 0 CHECK (protected >= 0),
            deferred INTEGER NOT NULL DEFAULT 0 CHECK (deferred >= 0),
            retained INTEGER NOT NULL DEFAULT 0 CHECK (retained >= 0)
        )""",
        """CREATE TABLE IF NOT EXISTS retention_event (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES retention_run(id),
            workspace_key TEXT NOT NULL,
            artifact_id INTEGER,
            action TEXT NOT NULL CHECK (action IN ('deletion_started', 'purged', 'protected', 'deferred', 'retained')),
            reason TEXT NOT NULL,
            storage_key TEXT,
            digest TEXT,
            object_version TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS retention_run_workspace_idx ON retention_run(workspace_key, started_at)",
        "CREATE INDEX IF NOT EXISTS retention_event_artifact_idx ON retention_event(artifact_id, created_at)",
    ),
)


POSTGRES_RETENTION_MIGRATION = _postgresize(SQLITE_RETENTION_MIGRATION)


SQLITE_RECOVERY_MIGRATION = Migration(
    4,
    "workspace_recovery_drills",
    (
        """CREATE TABLE IF NOT EXISTS recovery_drill (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            backup_id TEXT NOT NULL,
            operator_action TEXT NOT NULL,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT,
            status TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
            rpo_seconds INTEGER CHECK (rpo_seconds IS NULL OR rpo_seconds >= 0),
            rto_seconds INTEGER CHECK (rto_seconds IS NULL OR rto_seconds >= 0),
            integrity INTEGER NOT NULL DEFAULT 0 CHECK (integrity IN (0, 1)),
            failure_code TEXT
        )""",
        "CREATE INDEX IF NOT EXISTS recovery_drill_workspace_idx ON recovery_drill(workspace_key, started_at)",
    ),
)


POSTGRES_RECOVERY_MIGRATION = _postgresize(SQLITE_RECOVERY_MIGRATION)


SQLITE_MEMBERSHIP_MIGRATION = Migration(
    5,
    "workspace_memberships_and_audit_history",
    (
        """CREATE TABLE IF NOT EXISTS workspace_membership (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            identity_ref TEXT NOT NULL,
            issuer TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('analyst', 'compliance', 'product', 'operations', 'audit')),
            grants TEXT,
            active INTEGER NOT NULL CHECK (active IN (0, 1)),
            version INTEGER NOT NULL CHECK (version >= 1),
            previous_id INTEGER REFERENCES workspace_membership(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            actor_ref TEXT NOT NULL,
            reason TEXT NOT NULL,
            UNIQUE (workspace_key, identity_ref, version)
        )""",
        "CREATE INDEX IF NOT EXISTS workspace_membership_identity_idx ON workspace_membership(workspace_key, identity_ref, version)",
        "CREATE INDEX IF NOT EXISTS workspace_membership_active_idx ON workspace_membership(workspace_key, identity_ref, active)",
        """CREATE TABLE IF NOT EXISTS membership_audit (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            membership_id INTEGER NOT NULL REFERENCES workspace_membership(id),
            identity_ref TEXT NOT NULL,
            issuer TEXT NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('added', 'updated', 'deactivated', 'reactivated', 'legacy_bootstrap')),
            actor_ref TEXT NOT NULL,
            reason TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS membership_audit_identity_idx ON membership_audit(workspace_key, identity_ref, created_at)",
        """CREATE TRIGGER IF NOT EXISTS workspace_membership_immutable_update
           BEFORE UPDATE ON workspace_membership
           BEGIN SELECT RAISE(ABORT, 'membership history is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS workspace_membership_immutable_delete
           BEFORE DELETE ON workspace_membership
           BEGIN SELECT RAISE(ABORT, 'membership history is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS membership_audit_immutable_update
           BEFORE UPDATE ON membership_audit
           BEGIN SELECT RAISE(ABORT, 'membership audit is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS membership_audit_immutable_delete
           BEFORE DELETE ON membership_audit
           BEGIN SELECT RAISE(ABORT, 'membership audit is immutable'); END""",
    ),
)


POSTGRES_MEMBERSHIP_MIGRATION = Migration(
    SQLITE_MEMBERSHIP_MIGRATION.version,
    SQLITE_MEMBERSHIP_MIGRATION.name,
    tuple(statement for statement in _postgresize(SQLITE_MEMBERSHIP_MIGRATION).statements
          if not statement.startswith("CREATE TRIGGER")) + (
        """CREATE OR REPLACE FUNCTION membership_history_immutable() RETURNS trigger
           LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'membership history is immutable'; END; $$""",
        """CREATE TRIGGER workspace_membership_immutable
           BEFORE UPDATE OR DELETE ON workspace_membership
           FOR EACH ROW EXECUTE FUNCTION membership_history_immutable()""",
        """CREATE TRIGGER membership_audit_immutable
           BEFORE UPDATE OR DELETE ON membership_audit
           FOR EACH ROW EXECUTE FUNCTION membership_history_immutable()""",
    ),
)


SQLITE_DURABLE_JOBS_MIGRATION = Migration(
    6,
    "durable_processing_jobs",
    (
        "ALTER TABLE assessment_revision ADD COLUMN idempotency_key TEXT",
        "CREATE UNIQUE INDEX IF NOT EXISTS assessment_idempotency_idx ON assessment_revision(workspace_key, idempotency_key)",
        """CREATE TABLE IF NOT EXISTS durable_job (
            job_id TEXT PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            run_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            envelope TEXT NOT NULL,
            entity TEXT NOT NULL,
            stage TEXT NOT NULL CHECK (stage IN ('extraction', 'ocr', 'model_proposal')),
            source_id INTEGER NOT NULL,
            source_version INTEGER NOT NULL CHECK (source_version >= 1),
            source_digest TEXT NOT NULL,
            assessment INTEGER,
            assessment_revision INTEGER,
            profile_snapshot TEXT,
            baseline_snapshot TEXT,
            parser_version TEXT NOT NULL,
            model_version TEXT NOT NULL,
            template_version TEXT NOT NULL,
            configuration_version TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed', 'blocked')),
            current_stage TEXT NOT NULL,
            progress INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
            retry_count INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
            max_retries INTEGER NOT NULL DEFAULT 3 CHECK (max_retries BETWEEN 0 AND 10),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            queued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_at TEXT,
            completed_at TEXT,
            failure_code TEXT,
            outcome_code TEXT,
            next_action TEXT NOT NULL,
            lease_owner TEXT,
            lease_expires_at TEXT,
            correlation_id TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS durable_job_stage (
            job_id TEXT NOT NULL REFERENCES durable_job(job_id),
            stage TEXT NOT NULL CHECK (stage IN ('extraction', 'ocr', 'model_proposal')),
            run_id TEXT NOT NULL,
            ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
            status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed', 'blocked')),
            progress INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
            attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            retry_count INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_at TEXT,
            completed_at TEXT,
            failure_code TEXT,
            outcome_code TEXT,
            result_revision INTEGER,
            lease_owner TEXT,
            lease_expires_at TEXT,
            idempotency_key TEXT NOT NULL,
            PRIMARY KEY (job_id, stage),
            UNIQUE (idempotency_key)
        )""",
        """CREATE TABLE IF NOT EXISTS durable_job_audit (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            job_id TEXT NOT NULL REFERENCES durable_job(job_id),
            run_id TEXT NOT NULL,
            stage TEXT NOT NULL,
            event TEXT NOT NULL,
            idempotency_key TEXT NOT NULL UNIQUE,
            progress INTEGER,
            code TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS durable_job_workspace_idx ON durable_job(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS durable_job_idempotency_idx ON durable_job(workspace_key, idempotency_key)",
        "CREATE INDEX IF NOT EXISTS durable_job_lease_idx ON durable_job(status, lease_expires_at)",
        "CREATE INDEX IF NOT EXISTS durable_job_stage_lease_idx ON durable_job_stage(status, lease_expires_at)",
        "CREATE INDEX IF NOT EXISTS durable_job_stage_status_idx ON durable_job_stage(job_id, status, ordinal)",
        "CREATE INDEX IF NOT EXISTS durable_job_audit_job_idx ON durable_job_audit(job_id, created_at)",
        "CREATE INDEX IF NOT EXISTS durable_job_audit_idempotency_idx ON durable_job_audit(idempotency_key)",
    ),
)


POSTGRES_DURABLE_JOBS_MIGRATION = _postgresize(SQLITE_DURABLE_JOBS_MIGRATION)


SQLITE_JOB_FINGERPRINT_MIGRATION = Migration(
    7,
    "durable_job_request_fingerprints",
    ("ALTER TABLE durable_job ADD COLUMN request_fingerprint TEXT",),
)


POSTGRES_JOB_FINGERPRINT_MIGRATION = _postgresize(SQLITE_JOB_FINGERPRINT_MIGRATION)


SQLITE_JOB_RETRY_MIGRATION = Migration(
    8,
    "durable_job_retry_lineage",
    (
        "ALTER TABLE durable_job ADD COLUMN parent_job_id TEXT",
        """CREATE TABLE IF NOT EXISTS durable_job_retry (
            workspace_key TEXT NOT NULL,
            request_key TEXT NOT NULL,
            request_fingerprint TEXT NOT NULL,
            prior_job_id TEXT NOT NULL REFERENCES durable_job(job_id),
            result_job_id TEXT NOT NULL REFERENCES durable_job(job_id),
            stage TEXT NOT NULL CHECK (stage IN ('extraction', 'ocr', 'model_proposal')),
            mode TEXT NOT NULL CHECK (mode IN ('same_run', 'new_run', 'manual_review')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (workspace_key, request_key)
        )""",
        "CREATE INDEX IF NOT EXISTS durable_job_retry_request_idx ON durable_job_retry(workspace_key, request_key)",
        "CREATE INDEX IF NOT EXISTS durable_job_retry_prior_idx ON durable_job_retry(workspace_key, prior_job_id, created_at)",
    ),
)


POSTGRES_JOB_RETRY_MIGRATION = _postgresize(SQLITE_JOB_RETRY_MIGRATION)


SQLITE_EVIDENCE_SAFETY_MIGRATION = Migration(
    9,
    "evidence_safety_provenance",
    (
        "ALTER TABLE source ADD COLUMN parse_result_id TEXT",
        "ALTER TABLE source ADD COLUMN parse_result_digest TEXT",
        "ALTER TABLE source ADD COLUMN parser_version TEXT",
        "ALTER TABLE source ADD COLUMN configuration_version TEXT",
        "ALTER TABLE source ADD COLUMN blocker_code TEXT",
        "ALTER TABLE assessment_revision ADD COLUMN validation_state TEXT",
        "ALTER TABLE assessment_revision ADD COLUMN blocker_code TEXT",
        "ALTER TABLE assessment_revision ADD COLUMN parser_version TEXT",
        "ALTER TABLE assessment_revision ADD COLUMN model_version TEXT",
        "ALTER TABLE assessment_revision ADD COLUMN template_version TEXT",
        "ALTER TABLE assessment_revision ADD COLUMN configuration_version TEXT",
        "ALTER TABLE assessment_revision ADD COLUMN job_id TEXT",
        "ALTER TABLE assessment_revision ADD COLUMN run_id TEXT",
        "ALTER TABLE assessment_revision ADD COLUMN parse_result_id TEXT",
        "ALTER TABLE assessment_revision ADD COLUMN anchor_digest TEXT",
        "ALTER TABLE durable_job ADD COLUMN parse_result_id TEXT",
        "ALTER TABLE durable_job ADD COLUMN validation_state TEXT",
        "ALTER TABLE durable_job ADD COLUMN blocker_code TEXT",
        "CREATE INDEX IF NOT EXISTS assessment_provenance_idx ON assessment_revision(workspace_key, parse_result_id, job_id, run_id)",
        "CREATE INDEX IF NOT EXISTS durable_job_parse_result_idx ON durable_job(workspace_key, parse_result_id)",
    ),
)


POSTGRES_EVIDENCE_SAFETY_MIGRATION = _postgresize(SQLITE_EVIDENCE_SAFETY_MIGRATION)


SQLITE_PROCESSING_MONITORING_MIGRATION = Migration(
    10,
    "processing_monitoring_alerts",
    (
        """CREATE TABLE IF NOT EXISTS processing_alert (
            workspace_key TEXT NOT NULL,
            alert_key TEXT NOT NULL,
            severity TEXT NOT NULL CHECK (severity IN ('warning', 'critical')),
            component TEXT NOT NULL,
            metric TEXT NOT NULL,
            observed_value REAL NOT NULL,
            threshold REAL NOT NULL,
            runbook_ref TEXT NOT NULL,
            correlation_id TEXT NOT NULL,
            first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            occurrences INTEGER NOT NULL DEFAULT 1 CHECK (occurrences >= 1),
            PRIMARY KEY (workspace_key, alert_key)
        )""",
        "CREATE INDEX IF NOT EXISTS processing_alert_workspace_idx ON processing_alert(workspace_key, last_seen_at)",
        "CREATE INDEX IF NOT EXISTS processing_alert_dedupe_idx ON processing_alert(workspace_key, component, metric, alert_key)",
    ),
)


POSTGRES_PROCESSING_MONITORING_MIGRATION = _postgresize(SQLITE_PROCESSING_MONITORING_MIGRATION)


SQLITE_JIRA_INTEGRATION_MIGRATION = Migration(
    11,
    "jira_sandbox_integration_revisions",
    (
        """CREATE TABLE IF NOT EXISTS jira_integration_revision (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            revision INTEGER NOT NULL CHECK (revision >= 1),
            site TEXT NOT NULL,
            project_key TEXT NOT NULL,
            project_id TEXT,
            issue_type TEXT NOT NULL,
            issue_type_id TEXT,
            secret_reference TEXT NOT NULL,
            credential_version TEXT,
            validation_state TEXT NOT NULL CHECK (validation_state IN ('unvalidated', 'valid', 'failed')),
            enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
            validated_at TEXT,
            diagnostics TEXT NOT NULL,
            actor_ref TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, revision)
        )""",
        "CREATE INDEX IF NOT EXISTS jira_integration_revision_workspace_idx ON jira_integration_revision(workspace_key, revision)",
        """CREATE TABLE IF NOT EXISTS jira_integration_audit (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            integration_revision_id INTEGER NOT NULL REFERENCES jira_integration_revision(id),
            action TEXT NOT NULL CHECK (action IN ('save', 'validate', 'enable', 'disable', 'failure')),
            outcome TEXT NOT NULL,
            code TEXT NOT NULL,
            actor_ref TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS jira_integration_audit_workspace_idx ON jira_integration_audit(workspace_key, created_at)",
        """CREATE TRIGGER IF NOT EXISTS jira_integration_revision_immutable_update
           BEFORE UPDATE ON jira_integration_revision
           BEGIN SELECT RAISE(ABORT, 'Jira integration history is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_integration_revision_immutable_delete
           BEFORE DELETE ON jira_integration_revision
           BEGIN SELECT RAISE(ABORT, 'Jira integration history is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_integration_audit_immutable_update
           BEFORE UPDATE ON jira_integration_audit
           BEGIN SELECT RAISE(ABORT, 'Jira integration audit is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_integration_audit_immutable_delete
           BEFORE DELETE ON jira_integration_audit
           BEGIN SELECT RAISE(ABORT, 'Jira integration audit is immutable'); END""",
        """CREATE TABLE IF NOT EXISTS jira_mapping_revision (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            revision INTEGER NOT NULL CHECK (revision >= 1),
            mapping TEXT NOT NULL,
            required_fields TEXT NOT NULL,
            source TEXT NOT NULL CHECK (source IN ('environment-default', 'product')),
            actor_ref TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, revision)
        )""",
        "CREATE INDEX IF NOT EXISTS jira_mapping_revision_workspace_idx ON jira_mapping_revision(workspace_key, revision)",
        """CREATE TABLE IF NOT EXISTS jira_preview_snapshot (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            snapshot_id TEXT NOT NULL UNIQUE,
            target_revision INTEGER NOT NULL CHECK (target_revision >= 1),
            mapping_revision INTEGER NOT NULL CHECK (mapping_revision >= 1),
            assessment INTEGER NOT NULL CHECK (assessment >= 1),
            assessment_revision INTEGER NOT NULL CHECK (assessment_revision >= 1),
            story_pins TEXT NOT NULL,
            payload TEXT NOT NULL,
            diagnostics TEXT NOT NULL,
            eligible INTEGER NOT NULL CHECK (eligible IN (0, 1)),
            actor_ref TEXT NOT NULL,
            request_id TEXT NOT NULL,
            membership_version INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS jira_preview_snapshot_workspace_idx ON jira_preview_snapshot(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS jira_preview_snapshot_key_idx ON jira_preview_snapshot(snapshot_id)",
        """CREATE TRIGGER IF NOT EXISTS jira_mapping_revision_immutable_update
           BEFORE UPDATE ON jira_mapping_revision
           BEGIN SELECT RAISE(ABORT, 'Jira mapping history is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_mapping_revision_immutable_delete
           BEFORE DELETE ON jira_mapping_revision
           BEGIN SELECT RAISE(ABORT, 'Jira mapping history is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_preview_snapshot_immutable_update
           BEFORE UPDATE ON jira_preview_snapshot
           BEGIN SELECT RAISE(ABORT, 'Jira preview snapshots are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_preview_snapshot_immutable_delete
           BEFORE DELETE ON jira_preview_snapshot
           BEGIN SELECT RAISE(ABORT, 'Jira preview snapshots are immutable'); END""",
    ),
)


POSTGRES_JIRA_INTEGRATION_MIGRATION = Migration(
    SQLITE_JIRA_INTEGRATION_MIGRATION.version,
    SQLITE_JIRA_INTEGRATION_MIGRATION.name,
    tuple(statement for statement in _postgresize(SQLITE_JIRA_INTEGRATION_MIGRATION).statements
          if not statement.startswith("CREATE TRIGGER")) + (
        """CREATE OR REPLACE FUNCTION jira_integration_history_immutable() RETURNS trigger
           LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Jira integration history is immutable'; END; $$""",
        """CREATE TRIGGER jira_integration_revision_immutable
           BEFORE UPDATE OR DELETE ON jira_integration_revision
           FOR EACH ROW EXECUTE FUNCTION jira_integration_history_immutable()""",
        """CREATE TRIGGER jira_integration_audit_immutable
           BEFORE UPDATE OR DELETE ON jira_integration_audit
           FOR EACH ROW EXECUTE FUNCTION jira_integration_history_immutable()""",
        """CREATE TRIGGER jira_mapping_revision_immutable
           BEFORE UPDATE OR DELETE ON jira_mapping_revision
           FOR EACH ROW EXECUTE FUNCTION jira_integration_history_immutable()""",
        """CREATE TRIGGER jira_preview_snapshot_immutable
           BEFORE UPDATE OR DELETE ON jira_preview_snapshot
           FOR EACH ROW EXECUTE FUNCTION jira_integration_history_immutable()""",
    ),
)


SQLITE_JIRA_DISPATCH_MIGRATION = Migration(
    12,
    "jira_dispatch_intents_and_outcomes",
    (
        """CREATE TABLE IF NOT EXISTS jira_creation_intent (
            id INTEGER PRIMARY KEY,
            intent_id TEXT NOT NULL UNIQUE,
            workspace_key TEXT NOT NULL,
            snapshot_id TEXT NOT NULL,
            target_revision INTEGER NOT NULL CHECK (target_revision >= 1),
            site TEXT NOT NULL,
            project_key TEXT NOT NULL,
            project_id TEXT NOT NULL,
            issue_type TEXT NOT NULL,
            issue_type_id TEXT NOT NULL,
            mapping_revision INTEGER NOT NULL CHECK (mapping_revision >= 1),
            assessment INTEGER NOT NULL CHECK (assessment >= 1),
            assessment_revision INTEGER NOT NULL CHECK (assessment_revision >= 1),
            story_id TEXT NOT NULL,
            story_revision INTEGER NOT NULL CHECK (story_revision >= 1),
            story_digest TEXT NOT NULL,
            marker TEXT NOT NULL,
            compliance_approval_revision INTEGER NOT NULL CHECK (compliance_approval_revision >= 1),
            product_approval_revision INTEGER NOT NULL CHECK (product_approval_revision >= 1),
            membership_version INTEGER,
            actor_ref TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, target_revision, project_id, assessment, story_id)
        )""",
        "CREATE INDEX IF NOT EXISTS jira_creation_intent_workspace_idx ON jira_creation_intent(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS jira_creation_intent_story_idx ON jira_creation_intent(workspace_key, assessment, story_id, created_at)",
        "CREATE INDEX IF NOT EXISTS jira_creation_intent_key_idx ON jira_creation_intent(workspace_key, intent_id)",
        """CREATE TABLE IF NOT EXISTS jira_dispatch_attempt (
            id INTEGER PRIMARY KEY,
            attempt_id TEXT NOT NULL UNIQUE,
            intent_id TEXT NOT NULL REFERENCES jira_creation_intent(intent_id),
            workspace_key TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            request_fingerprint TEXT NOT NULL,
            request_id TEXT NOT NULL,
            actor_ref TEXT NOT NULL,
            attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, idempotency_key),
            UNIQUE (intent_id, attempt_number)
        )""",
        "CREATE INDEX IF NOT EXISTS jira_dispatch_attempt_workspace_idx ON jira_dispatch_attempt(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS jira_dispatch_attempt_key_idx ON jira_dispatch_attempt(workspace_key, idempotency_key)",
        "CREATE INDEX IF NOT EXISTS jira_dispatch_attempt_intent_idx ON jira_dispatch_attempt(intent_id, attempt_number)",
        """CREATE TABLE IF NOT EXISTS jira_dispatch_outcome (
            id INTEGER PRIMARY KEY,
            attempt_id TEXT NOT NULL UNIQUE REFERENCES jira_dispatch_attempt(attempt_id),
            workspace_key TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('succeeded', 'failed', 'uncertain')),
            issue_key TEXT,
            issue_url TEXT,
            failure_code TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS jira_dispatch_outcome_attempt_idx ON jira_dispatch_outcome(workspace_key, attempt_id)",
        """CREATE TABLE IF NOT EXISTS jira_dispatch_audit (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            intent_id TEXT NOT NULL REFERENCES jira_creation_intent(intent_id),
            attempt_id TEXT REFERENCES jira_dispatch_attempt(attempt_id),
            story_id TEXT NOT NULL,
            event TEXT NOT NULL CHECK (event IN ('claimed', 'outcome_recorded')),
            code TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS jira_dispatch_audit_workspace_idx ON jira_dispatch_audit(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS jira_dispatch_audit_intent_idx ON jira_dispatch_audit(intent_id, created_at)",
        """CREATE TRIGGER IF NOT EXISTS jira_creation_intent_immutable_update
           BEFORE UPDATE ON jira_creation_intent
           BEGIN SELECT RAISE(ABORT, 'Jira creation intents are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_creation_intent_immutable_delete
           BEFORE DELETE ON jira_creation_intent
           BEGIN SELECT RAISE(ABORT, 'Jira creation intents are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_dispatch_attempt_immutable_update
           BEFORE UPDATE ON jira_dispatch_attempt
           BEGIN SELECT RAISE(ABORT, 'Jira dispatch attempts are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_dispatch_attempt_immutable_delete
           BEFORE DELETE ON jira_dispatch_attempt
           BEGIN SELECT RAISE(ABORT, 'Jira dispatch attempts are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_dispatch_outcome_immutable_update
           BEFORE UPDATE ON jira_dispatch_outcome
           BEGIN SELECT RAISE(ABORT, 'Jira dispatch outcomes are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_dispatch_outcome_immutable_delete
           BEFORE DELETE ON jira_dispatch_outcome
           BEGIN SELECT RAISE(ABORT, 'Jira dispatch outcomes are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_dispatch_audit_immutable_update
           BEFORE UPDATE ON jira_dispatch_audit
           BEGIN SELECT RAISE(ABORT, 'Jira dispatch audit is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_dispatch_audit_immutable_delete
           BEFORE DELETE ON jira_dispatch_audit
           BEGIN SELECT RAISE(ABORT, 'Jira dispatch audit is immutable'); END""",
    ),
)


POSTGRES_JIRA_DISPATCH_MIGRATION = Migration(
    SQLITE_JIRA_DISPATCH_MIGRATION.version,
    SQLITE_JIRA_DISPATCH_MIGRATION.name,
    tuple(statement for statement in _postgresize(SQLITE_JIRA_DISPATCH_MIGRATION).statements
          if not statement.startswith("CREATE TRIGGER")) + (
        """CREATE OR REPLACE FUNCTION jira_dispatch_history_immutable() RETURNS trigger
           LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Jira dispatch history is immutable'; END; $$""",
        """CREATE TRIGGER jira_creation_intent_immutable
           BEFORE UPDATE OR DELETE ON jira_creation_intent
           FOR EACH ROW EXECUTE FUNCTION jira_dispatch_history_immutable()""",
        """CREATE TRIGGER jira_dispatch_attempt_immutable
           BEFORE UPDATE OR DELETE ON jira_dispatch_attempt
           FOR EACH ROW EXECUTE FUNCTION jira_dispatch_history_immutable()""",
        """CREATE TRIGGER jira_dispatch_outcome_immutable
           BEFORE UPDATE OR DELETE ON jira_dispatch_outcome
           FOR EACH ROW EXECUTE FUNCTION jira_dispatch_history_immutable()""",
        """CREATE TRIGGER jira_dispatch_audit_immutable
           BEFORE UPDATE OR DELETE ON jira_dispatch_audit
           FOR EACH ROW EXECUTE FUNCTION jira_dispatch_history_immutable()""",
    ),
)


SQLITE_JIRA_RECONCILIATION_MIGRATION = Migration(
    13,
    "jira_reconciliation_evidence_and_decisions",
    (
        """CREATE TABLE IF NOT EXISTS jira_reconciliation_evidence (
            id INTEGER PRIMARY KEY,
            evidence_id TEXT NOT NULL UNIQUE,
            workspace_key TEXT NOT NULL,
            intent_id TEXT NOT NULL REFERENCES jira_creation_intent(intent_id),
            attempt_id TEXT NOT NULL REFERENCES jira_dispatch_attempt(attempt_id),
            status TEXT NOT NULL CHECK (status IN ('succeeded', 'held', 'in_progress')),
            evidence_code TEXT NOT NULL,
            issue_key TEXT,
            issue_url TEXT,
            actor_ref TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, attempt_id, request_id)
        )""",
        "CREATE INDEX IF NOT EXISTS jira_reconciliation_evidence_workspace_idx ON jira_reconciliation_evidence(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS jira_reconciliation_evidence_attempt_idx ON jira_reconciliation_evidence(attempt_id, created_at)",
        """CREATE TABLE IF NOT EXISTS jira_reconciliation_decision (
            id INTEGER PRIMARY KEY,
            decision_id TEXT NOT NULL UNIQUE,
            workspace_key TEXT NOT NULL,
            intent_id TEXT NOT NULL REFERENCES jira_creation_intent(intent_id),
            attempt_id TEXT NOT NULL REFERENCES jira_dispatch_attempt(attempt_id),
            decision TEXT NOT NULL CHECK (decision IN ('hold', 'abandon')),
            rationale TEXT NOT NULL,
            actor_ref TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, attempt_id, request_id)
        )""",
        "CREATE INDEX IF NOT EXISTS jira_reconciliation_decision_workspace_idx ON jira_reconciliation_decision(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS jira_reconciliation_decision_attempt_idx ON jira_reconciliation_decision(attempt_id, created_at)",
        """CREATE TRIGGER IF NOT EXISTS jira_reconciliation_evidence_immutable_update
           BEFORE UPDATE ON jira_reconciliation_evidence
           BEGIN SELECT RAISE(ABORT, 'Jira reconciliation evidence is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_reconciliation_evidence_immutable_delete
           BEFORE DELETE ON jira_reconciliation_evidence
           BEGIN SELECT RAISE(ABORT, 'Jira reconciliation evidence is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_reconciliation_decision_immutable_update
           BEFORE UPDATE ON jira_reconciliation_decision
           BEGIN SELECT RAISE(ABORT, 'Jira reconciliation decisions are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS jira_reconciliation_decision_immutable_delete
           BEFORE DELETE ON jira_reconciliation_decision
           BEGIN SELECT RAISE(ABORT, 'Jira reconciliation decisions are immutable'); END""",
    ),
)


POSTGRES_JIRA_RECONCILIATION_MIGRATION = Migration(
    SQLITE_JIRA_RECONCILIATION_MIGRATION.version,
    SQLITE_JIRA_RECONCILIATION_MIGRATION.name,
    tuple(statement for statement in _postgresize(SQLITE_JIRA_RECONCILIATION_MIGRATION).statements
          if not statement.startswith("CREATE TRIGGER")) + (
        """CREATE OR REPLACE FUNCTION jira_reconciliation_history_immutable() RETURNS trigger
           LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Jira reconciliation history is immutable'; END; $$""",
        """CREATE TRIGGER jira_reconciliation_evidence_immutable
           BEFORE UPDATE OR DELETE ON jira_reconciliation_evidence
           FOR EACH ROW EXECUTE FUNCTION jira_reconciliation_history_immutable()""",
        """CREATE TRIGGER jira_reconciliation_decision_immutable
           BEFORE UPDATE OR DELETE ON jira_reconciliation_decision
           FOR EACH ROW EXECUTE FUNCTION jira_reconciliation_history_immutable()""",
    ),
)


SQLITE_SCENARIO_VALIDATION_MIGRATION = Migration(
    14,
    "representative_scenario_validation",
    (
        """CREATE TABLE IF NOT EXISTS scenario_manifest (
            id INTEGER PRIMARY KEY,
            manifest_id TEXT NOT NULL,
            workspace_key TEXT NOT NULL,
            version INTEGER NOT NULL CHECK (version >= 1),
            digest TEXT NOT NULL,
            manifest TEXT NOT NULL,
            actor_ref TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, manifest_id, version),
            UNIQUE (workspace_key, manifest_id, digest)
        )""",
        "CREATE INDEX IF NOT EXISTS scenario_manifest_workspace_idx ON scenario_manifest(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS scenario_manifest_identity_idx ON scenario_manifest(workspace_key, manifest_id, version)",
        """CREATE TABLE IF NOT EXISTS scenario_run (
            id INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL UNIQUE,
            manifest_id TEXT NOT NULL,
            manifest_version INTEGER NOT NULL CHECK (manifest_version >= 1),
            workspace_key TEXT NOT NULL,
            scenario_id TEXT NOT NULL,
            scenario_fingerprint TEXT NOT NULL,
            assessment INTEGER,
            assessment_revision INTEGER,
            source_id INTEGER,
            status TEXT NOT NULL CHECK (status IN ('passed', 'blocked', 'incomplete', 'failed')),
            expected_outcome TEXT NOT NULL CHECK (expected_outcome IN ('passed', 'blocked', 'incomplete')),
            observed_outcome TEXT NOT NULL CHECK (observed_outcome IN ('passed', 'blocked', 'incomplete')),
            blocker_code TEXT,
            trace TEXT NOT NULL,
            actor_ref TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, manifest_id, manifest_version, scenario_id)
        )""",
        "CREATE INDEX IF NOT EXISTS scenario_run_workspace_idx ON scenario_run(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS scenario_run_manifest_idx ON scenario_run(workspace_key, manifest_id, created_at)",
        "CREATE INDEX IF NOT EXISTS scenario_run_identity_idx ON scenario_run(workspace_key, manifest_id, scenario_id, scenario_fingerprint)",
        """CREATE TRIGGER IF NOT EXISTS scenario_manifest_immutable_update
           BEFORE UPDATE ON scenario_manifest
           BEGIN SELECT RAISE(ABORT, 'scenario manifests are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS scenario_manifest_immutable_delete
           BEFORE DELETE ON scenario_manifest
           BEGIN SELECT RAISE(ABORT, 'scenario manifests are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS scenario_run_immutable_update
           BEFORE UPDATE ON scenario_run
           BEGIN SELECT RAISE(ABORT, 'scenario runs are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS scenario_run_immutable_delete
           BEFORE DELETE ON scenario_run
           BEGIN SELECT RAISE(ABORT, 'scenario runs are immutable'); END""",
    ),
)


POSTGRES_SCENARIO_VALIDATION_MIGRATION = Migration(
    SQLITE_SCENARIO_VALIDATION_MIGRATION.version,
    SQLITE_SCENARIO_VALIDATION_MIGRATION.name,
    tuple(statement for statement in _postgresize(SQLITE_SCENARIO_VALIDATION_MIGRATION).statements
          if not statement.startswith("CREATE TRIGGER")) + (
        """CREATE OR REPLACE FUNCTION scenario_validation_history_immutable() RETURNS trigger
           LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'scenario validation history is immutable'; END; $$""",
        """CREATE TRIGGER scenario_manifest_immutable
           BEFORE UPDATE OR DELETE ON scenario_manifest
           FOR EACH ROW EXECUTE FUNCTION scenario_validation_history_immutable()""",
        """CREATE TRIGGER scenario_run_immutable
           BEFORE UPDATE OR DELETE ON scenario_run
           FOR EACH ROW EXECUTE FUNCTION scenario_validation_history_immutable()""",
    ),
)


SQLITE_SECURITY_ACCEPTANCE_MIGRATION = Migration(
    15,
    "security_acceptance_history",
    (
        """CREATE TABLE IF NOT EXISTS security_acceptance_manifest (
            id INTEGER PRIMARY KEY,
            manifest_id TEXT NOT NULL,
            workspace_key TEXT NOT NULL,
            version INTEGER NOT NULL CHECK (version >= 1),
            digest TEXT NOT NULL,
            evidence_mode TEXT NOT NULL CHECK (evidence_mode IN ('deterministic_local', 'staging_provider', 'combined')),
            scope TEXT NOT NULL,
            manifest TEXT NOT NULL,
            actor_ref TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, manifest_id, version),
            UNIQUE (workspace_key, manifest_id, digest)
        )""",
        "CREATE INDEX IF NOT EXISTS security_acceptance_manifest_workspace_idx ON security_acceptance_manifest(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS security_acceptance_manifest_identity_idx ON security_acceptance_manifest(workspace_key, manifest_id, version)",
        """CREATE TABLE IF NOT EXISTS security_acceptance_result (
            id INTEGER PRIMARY KEY,
            result_id TEXT NOT NULL UNIQUE,
            manifest_id TEXT NOT NULL,
            manifest_version INTEGER NOT NULL CHECK (manifest_version >= 1),
            workspace_key TEXT NOT NULL,
            test_id TEXT NOT NULL,
            control_code TEXT NOT NULL,
            category TEXT NOT NULL,
            mandatory INTEGER NOT NULL CHECK (mandatory IN (0, 1)),
            expected_outcome TEXT NOT NULL CHECK (expected_outcome IN ('passed', 'denied')),
            outcome TEXT NOT NULL CHECK (outcome IN ('passed', 'denied', 'failed', 'incomplete')),
            evidence_source TEXT NOT NULL CHECK (evidence_source IN ('deterministic_local', 'staging_provider')),
            correlation_id TEXT NOT NULL,
            actor_ref TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            audit_code TEXT,
            audit_recorded INTEGER NOT NULL CHECK (audit_recorded IN (0, 1)),
            disclosed INTEGER NOT NULL CHECK (disclosed IN (0, 1)),
            owner TEXT NOT NULL,
            next_action TEXT NOT NULL,
            result_fingerprint TEXT NOT NULL,
            result TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, manifest_id, manifest_version, test_id, control_code)
        )""",
        "CREATE INDEX IF NOT EXISTS security_acceptance_result_workspace_idx ON security_acceptance_result(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS security_acceptance_result_manifest_idx ON security_acceptance_result(workspace_key, manifest_id, manifest_version, created_at)",
        "CREATE INDEX IF NOT EXISTS security_acceptance_result_identity_idx ON security_acceptance_result(workspace_key, manifest_id, test_id, control_code, result_fingerprint)",
        """CREATE TRIGGER IF NOT EXISTS security_acceptance_manifest_immutable_update
           BEFORE UPDATE ON security_acceptance_manifest
           BEGIN SELECT RAISE(ABORT, 'security acceptance manifests are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS security_acceptance_manifest_immutable_delete
           BEFORE DELETE ON security_acceptance_manifest
           BEGIN SELECT RAISE(ABORT, 'security acceptance manifests are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS security_acceptance_result_immutable_update
           BEFORE UPDATE ON security_acceptance_result
           BEGIN SELECT RAISE(ABORT, 'security acceptance results are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS security_acceptance_result_immutable_delete
           BEFORE DELETE ON security_acceptance_result
           BEGIN SELECT RAISE(ABORT, 'security acceptance results are immutable'); END""",
    ),
)


POSTGRES_SECURITY_ACCEPTANCE_MIGRATION = Migration(
    SQLITE_SECURITY_ACCEPTANCE_MIGRATION.version,
    SQLITE_SECURITY_ACCEPTANCE_MIGRATION.name,
    tuple(statement for statement in _postgresize(SQLITE_SECURITY_ACCEPTANCE_MIGRATION).statements
          if not statement.startswith("CREATE TRIGGER")) + (
        """CREATE OR REPLACE FUNCTION security_acceptance_history_immutable() RETURNS trigger
           LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'security acceptance history is immutable'; END; $$""",
        """CREATE TRIGGER security_acceptance_manifest_immutable
           BEFORE UPDATE OR DELETE ON security_acceptance_manifest
           FOR EACH ROW EXECUTE FUNCTION security_acceptance_history_immutable()""",
        """CREATE TRIGGER security_acceptance_result_immutable
           BEFORE UPDATE OR DELETE ON security_acceptance_result
           FOR EACH ROW EXECUTE FUNCTION security_acceptance_history_immutable()""",
    ),
)


SQLITE_RECOVERY_PERFORMANCE_MIGRATION = Migration(
    16,
    "recovery_performance_acceptance",
    (
        """CREATE TABLE IF NOT EXISTS recovery_performance_acceptance (
            id INTEGER PRIMARY KEY,
            acceptance_id TEXT NOT NULL UNIQUE,
            workspace_key TEXT NOT NULL,
            recovery_source TEXT NOT NULL CHECK (recovery_source IN ('deterministic_local', 'staging_provider')),
            performance_source TEXT NOT NULL CHECK (performance_source IN ('deterministic_local', 'staging_provider')),
            status TEXT NOT NULL CHECK (status IN ('ready', 'blocked', 'incomplete')),
            recovery TEXT NOT NULL,
            performance TEXT NOT NULL,
            comparison TEXT NOT NULL,
            owner TEXT NOT NULL,
            remediation TEXT NOT NULL,
            correlation_id TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            actor_ref TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, acceptance_id, fingerprint)
        )""",
        "CREATE INDEX IF NOT EXISTS recovery_performance_acceptance_workspace_idx ON recovery_performance_acceptance(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS recovery_performance_acceptance_identity_idx ON recovery_performance_acceptance(workspace_key, acceptance_id, fingerprint)",
        """CREATE TRIGGER IF NOT EXISTS recovery_performance_acceptance_immutable_update
           BEFORE UPDATE ON recovery_performance_acceptance
           BEGIN SELECT RAISE(ABORT, 'recovery performance acceptance is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS recovery_performance_acceptance_immutable_delete
           BEFORE DELETE ON recovery_performance_acceptance
           BEGIN SELECT RAISE(ABORT, 'recovery performance acceptance is immutable'); END""",
    ),
)


POSTGRES_RECOVERY_PERFORMANCE_MIGRATION = Migration(
    SQLITE_RECOVERY_PERFORMANCE_MIGRATION.version,
    SQLITE_RECOVERY_PERFORMANCE_MIGRATION.name,
    tuple(statement for statement in _postgresize(SQLITE_RECOVERY_PERFORMANCE_MIGRATION).statements
          if not statement.startswith("CREATE TRIGGER")) + (
        """CREATE OR REPLACE FUNCTION recovery_performance_acceptance_immutable() RETURNS trigger
           LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'recovery performance acceptance is immutable'; END; $$""",
        """CREATE TRIGGER recovery_performance_acceptance_immutable
           BEFORE UPDATE OR DELETE ON recovery_performance_acceptance
           FOR EACH ROW EXECUTE FUNCTION recovery_performance_acceptance_immutable()""",
    ),
)


SQLITE_PILOT_RELEASE_MIGRATION = Migration(
    17,
    "controlled_pilot_release_ledger",
    (
        """CREATE TABLE IF NOT EXISTS pilot_release_decision (
            id INTEGER PRIMARY KEY,
            decision_id TEXT NOT NULL,
            workspace_key TEXT NOT NULL,
            revision INTEGER NOT NULL CHECK (revision >= 1),
            state TEXT NOT NULL CHECK (state IN ('prepared', 'approved', 'rejected', 'rolled_back', 'withdrawn')),
            checklist_fingerprint TEXT NOT NULL,
            checklist TEXT NOT NULL,
            scope TEXT NOT NULL,
            evidence_references TEXT NOT NULL,
            risks TEXT NOT NULL,
            rollback_criteria TEXT NOT NULL,
            actor_ref TEXT NOT NULL,
            actor_role TEXT NOT NULL CHECK (actor_role IN ('compliance', 'product', 'operations')),
            reason TEXT NOT NULL,
            environment TEXT NOT NULL,
            external_write_stop INTEGER NOT NULL CHECK (external_write_stop IN (0, 1)),
            recovery_evidence TEXT,
            correlation_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, decision_id, revision),
            UNIQUE (workspace_key, decision_id, state, revision)
        )""",
        "CREATE INDEX IF NOT EXISTS pilot_release_decision_workspace_idx ON pilot_release_decision(workspace_key, created_at)",
        "CREATE INDEX IF NOT EXISTS pilot_release_decision_identity_idx ON pilot_release_decision(workspace_key, decision_id, revision)",
        "CREATE UNIQUE INDEX IF NOT EXISTS pilot_release_decision_request_idx ON pilot_release_decision(workspace_key, request_id)",
        """CREATE TABLE IF NOT EXISTS pilot_release_attestation (
            id INTEGER PRIMARY KEY,
            attestation_id TEXT NOT NULL UNIQUE,
            decision_id TEXT NOT NULL,
            workspace_key TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('compliance', 'product', 'operations')),
            actor_ref TEXT NOT NULL,
            rationale TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            correlation_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, decision_id, role)
        )""",
        "CREATE INDEX IF NOT EXISTS pilot_release_attestation_decision_idx ON pilot_release_attestation(workspace_key, decision_id, created_at)",
        "CREATE INDEX IF NOT EXISTS pilot_release_attestation_identity_idx ON pilot_release_attestation(workspace_key, actor_ref, created_at)",
        """CREATE TABLE IF NOT EXISTS pilot_release_exception (
            id INTEGER PRIMARY KEY,
            exception_id TEXT NOT NULL UNIQUE,
            decision_id TEXT NOT NULL,
            workspace_key TEXT NOT NULL,
            blocker_code TEXT NOT NULL,
            owner_ref TEXT NOT NULL,
            owner_role TEXT NOT NULL CHECK (owner_role IN ('compliance', 'product', 'operations')),
            rationale TEXT NOT NULL,
            compensating_control TEXT NOT NULL,
            risk_treatment TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            rollback_criteria TEXT NOT NULL,
            correlation_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (workspace_key, decision_id, blocker_code)
        )""",
        "CREATE INDEX IF NOT EXISTS pilot_release_exception_decision_idx ON pilot_release_exception(workspace_key, decision_id, created_at)",
        "CREATE INDEX IF NOT EXISTS pilot_release_exception_identity_idx ON pilot_release_exception(workspace_key, owner_ref, expires_at)",
        """CREATE TRIGGER IF NOT EXISTS pilot_release_decision_immutable_update
           BEFORE UPDATE ON pilot_release_decision
           BEGIN SELECT RAISE(ABORT, 'pilot release decision history is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS pilot_release_decision_immutable_delete
           BEFORE DELETE ON pilot_release_decision
           BEGIN SELECT RAISE(ABORT, 'pilot release decision history is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS pilot_release_attestation_immutable_update
           BEFORE UPDATE ON pilot_release_attestation
           BEGIN SELECT RAISE(ABORT, 'pilot release attestations are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS pilot_release_attestation_immutable_delete
           BEFORE DELETE ON pilot_release_attestation
           BEGIN SELECT RAISE(ABORT, 'pilot release attestations are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS pilot_release_exception_immutable_update
           BEFORE UPDATE ON pilot_release_exception
           BEGIN SELECT RAISE(ABORT, 'pilot release exceptions are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS pilot_release_exception_immutable_delete
           BEFORE DELETE ON pilot_release_exception
           BEGIN SELECT RAISE(ABORT, 'pilot release exceptions are immutable'); END""",
        "DROP TRIGGER IF EXISTS workspace_membership_immutable_update",
        "DROP TRIGGER IF EXISTS workspace_membership_immutable_delete",
        "DROP TRIGGER IF EXISTS membership_audit_immutable_update",
        "DROP TRIGGER IF EXISTS membership_audit_immutable_delete",
        "PRAGMA foreign_keys = OFF",
        "ALTER TABLE membership_audit RENAME TO membership_audit_legacy",
        "ALTER TABLE workspace_membership RENAME TO workspace_membership_legacy",
        """CREATE TABLE workspace_membership (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            identity_ref TEXT NOT NULL,
            issuer TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('analyst', 'compliance', 'product', 'operations', 'audit')),
            grants TEXT,
            active INTEGER NOT NULL CHECK (active IN (0, 1)),
            version INTEGER NOT NULL CHECK (version >= 1),
            previous_id INTEGER REFERENCES workspace_membership(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            actor_ref TEXT NOT NULL,
            reason TEXT NOT NULL,
            UNIQUE (workspace_key, identity_ref, version)
        )""",
        """INSERT INTO workspace_membership
            (id, workspace_key, identity_ref, issuer, role, grants, active, version, previous_id,
             created_at, updated_at, actor_ref, reason)
            SELECT id, workspace_key, identity_ref, issuer, role, grants, active, version, previous_id,
                   created_at, updated_at, actor_ref, reason
            FROM workspace_membership_legacy""",
        """CREATE TABLE membership_audit (
            id INTEGER PRIMARY KEY,
            workspace_key TEXT NOT NULL,
            membership_id INTEGER NOT NULL REFERENCES workspace_membership(id),
            identity_ref TEXT NOT NULL,
            issuer TEXT NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('added', 'updated', 'deactivated', 'reactivated', 'legacy_bootstrap')),
            actor_ref TEXT NOT NULL,
            reason TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        """INSERT INTO membership_audit
            (id, workspace_key, membership_id, identity_ref, issuer, action, actor_ref, reason, request_id, created_at)
            SELECT id, workspace_key, membership_id, identity_ref, issuer, action, actor_ref, reason, request_id, created_at
            FROM membership_audit_legacy""",
        "DROP TABLE membership_audit_legacy",
        "DROP TABLE workspace_membership_legacy",
        "PRAGMA foreign_keys = ON",
        "CREATE INDEX IF NOT EXISTS workspace_membership_identity_idx ON workspace_membership(workspace_key, identity_ref, version)",
        "CREATE INDEX IF NOT EXISTS workspace_membership_active_idx ON workspace_membership(workspace_key, identity_ref, active)",
        "CREATE INDEX IF NOT EXISTS membership_audit_identity_idx ON membership_audit(workspace_key, identity_ref, created_at)",
        """CREATE TRIGGER IF NOT EXISTS workspace_membership_immutable_update
           BEFORE UPDATE ON workspace_membership
           BEGIN SELECT RAISE(ABORT, 'membership history is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS workspace_membership_immutable_delete
           BEFORE DELETE ON workspace_membership
           BEGIN SELECT RAISE(ABORT, 'membership history is immutable'); END""",
    ),
)


POSTGRES_PILOT_RELEASE_MIGRATION = Migration(
    SQLITE_PILOT_RELEASE_MIGRATION.version,
    SQLITE_PILOT_RELEASE_MIGRATION.name,
    tuple(statement for statement in _postgresize(SQLITE_PILOT_RELEASE_MIGRATION).statements
          if not statement.startswith("CREATE TRIGGER")
          and not statement.startswith("DROP TRIGGER")
          and not statement.startswith("PRAGMA foreign_keys")
          and not statement.startswith("ALTER TABLE membership_audit")
          and not statement.startswith("ALTER TABLE workspace_membership")
          and not statement.startswith("CREATE TABLE workspace_membership")
          and not statement.startswith("INSERT INTO workspace_membership")
          and not statement.startswith("CREATE TABLE membership_audit")
          and not statement.startswith("INSERT INTO membership_audit")
          and not statement.startswith("DROP TABLE membership_audit_legacy")
          and not statement.startswith("DROP TABLE workspace_membership_legacy")) + (
        "ALTER TABLE workspace_membership DROP CONSTRAINT IF EXISTS workspace_membership_role_check",
        "ALTER TABLE workspace_membership ADD CONSTRAINT workspace_membership_role_check CHECK (role IN ('analyst', 'compliance', 'product', 'operations', 'audit'))",
        """CREATE OR REPLACE FUNCTION pilot_release_history_immutable() RETURNS trigger
           LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'pilot release history is immutable'; END; $$""",
        """CREATE TRIGGER pilot_release_decision_immutable
           BEFORE UPDATE OR DELETE ON pilot_release_decision
           FOR EACH ROW EXECUTE FUNCTION pilot_release_history_immutable()""",
        """CREATE TRIGGER pilot_release_attestation_immutable
           BEFORE UPDATE OR DELETE ON pilot_release_attestation
           FOR EACH ROW EXECUTE FUNCTION pilot_release_history_immutable()""",
        """CREATE TRIGGER pilot_release_exception_immutable
           BEFORE UPDATE OR DELETE ON pilot_release_exception
           FOR EACH ROW EXECUTE FUNCTION pilot_release_history_immutable()""",
    ),
)


def _execute(connection, statement, params=()):
    return connection.execute(statement, params)


def _has_column(connection, dialect, table, column):
    if dialect == "sqlite":
        return column in {row[1] for row in _execute(connection, f'PRAGMA table_info("{table}")').fetchall()}
    return bool(_execute(connection, "SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=%s AND column_name=%s", (table, column)).fetchone())


def _has_table(connection, dialect, table):
    if dialect == "sqlite":
        return bool(_execute(connection, "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())
    return bool(_execute(connection, "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name=%s", (table,)).fetchone())


def _close(connection):
    close = getattr(connection, "close", None)
    if close:
        close()


def _rollback(connection):
    rollback = getattr(connection, "rollback", None)
    if rollback:
        rollback()


def _ensure_workspace_ownership(connection, dialect):
    """Add ownership to pre-Story-3.3 databases and backfill safely."""
    for table in ("source", "catalog_revision", "pilot_observation"):
        if not _has_column(connection, dialect, table, "workspace_key"):
            _execute(connection, f"ALTER TABLE {table} ADD COLUMN workspace_key TEXT")
    if dialect == "sqlite":
        unique_digest = False
        for index in _execute(connection, "PRAGMA index_list(\"source\")").fetchall():
            if not index[2]:
                continue
            columns = [row[2] for row in _execute(connection, f'PRAGMA index_info("{index[1]}")').fetchall()]
            if columns == ["digest"]:
                unique_digest = True
                break
        if unique_digest:
            # Digest equality is not ownership. Rebuild the legacy table so
            # two workspaces may independently retain identical evidence.
            _execute(connection, "PRAGMA foreign_keys = OFF")
            _execute(connection, """CREATE TABLE source_workspace_owned (
                id INTEGER PRIMARY KEY, workspace_key TEXT,
                publisher TEXT NOT NULL, source_url TEXT NOT NULL, final_url TEXT NOT NULL,
                version INTEGER NOT NULL, content_type TEXT NOT NULL, digest TEXT NOT NULL,
                raw BLOB NOT NULL, title TEXT, reference TEXT, publication_date TEXT,
                body_text TEXT NOT NULL, parse_status TEXT NOT NULL,
                parse_result_id TEXT, parse_result_digest TEXT, parser_version TEXT,
                configuration_version TEXT, blocker_code TEXT,
                imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (workspace_key, final_url, version)
            )""")
            _execute(connection, """INSERT INTO source_workspace_owned
                (id, workspace_key, publisher, source_url, final_url, version, content_type, digest, raw,
                 title, reference, publication_date, body_text, parse_status, parse_result_id,
                 parse_result_digest, parser_version, configuration_version, blocker_code, imported_at)
                SELECT id, workspace_key, publisher, source_url, final_url, version, content_type, digest, raw,
                       title, reference, publication_date, body_text, parse_status,
                       parse_result_id, parse_result_digest, parser_version, configuration_version, blocker_code, imported_at
                FROM source""")
            _execute(connection, "DROP TABLE source")
            _execute(connection, "ALTER TABLE source_workspace_owned RENAME TO source")
            _execute(connection, "PRAGMA foreign_keys = ON")
            _execute(connection, "CREATE INDEX IF NOT EXISTS source_final_url_idx ON source(final_url)")
        _execute(connection, "CREATE INDEX IF NOT EXISTS source_workspace_idx ON source(workspace_key, final_url, version)")
        _execute(connection, "CREATE INDEX IF NOT EXISTS source_parse_result_idx ON source(workspace_key, parse_result_id)")
        _execute(connection, "CREATE INDEX IF NOT EXISTS catalog_workspace_idx ON catalog_revision(workspace_key, kind, id)")
        _execute(connection, "CREATE INDEX IF NOT EXISTS pilot_workspace_idx ON pilot_observation(workspace_key, recorded_at)")
    else:
        # PostgreSQL's inline UNIQUE constraints from the pre-ownership
        # schema are global. Replace them with workspace-scoped equivalents
        # before serving a shared database.
        for constraint in (
                "source_digest_key",
                "source_final_url_version_key",
                "pilot_observation_benchmark_segment_issuer_quality_track_metric_blocker_key"):
            _execute(connection, f"ALTER TABLE {'pilot_observation' if constraint.startswith('pilot_') else 'source'} DROP CONSTRAINT IF EXISTS {constraint}")
        _execute(connection, "CREATE UNIQUE INDEX IF NOT EXISTS source_workspace_digest_idx ON source(workspace_key, digest)")
        _execute(connection, "CREATE UNIQUE INDEX IF NOT EXISTS source_workspace_final_url_idx ON source(workspace_key, final_url, version)")
        _execute(connection, "CREATE UNIQUE INDEX IF NOT EXISTS pilot_workspace_unique_idx ON pilot_observation(workspace_key, benchmark, segment, issuer, quality, track, metric, blocker)")
        _execute(connection, "CREATE INDEX IF NOT EXISTS source_workspace_idx ON source(workspace_key, final_url, version)")
        _execute(connection, "CREATE INDEX IF NOT EXISTS source_parse_result_idx ON source(workspace_key, parse_result_id)")
        _execute(connection, "CREATE INDEX IF NOT EXISTS catalog_workspace_idx ON catalog_revision(workspace_key, kind, id)")
        _execute(connection, "CREATE INDEX IF NOT EXISTS pilot_workspace_idx ON pilot_observation(workspace_key, recorded_at)")
    identity = _execute(connection, "SELECT key FROM workspace_identity WHERE singleton = 1").fetchone()
    if identity:
        workspace_key = identity[0]
        for table in ("source", "catalog_revision", "pilot_observation"):
            _execute(connection, f"UPDATE {table} SET workspace_key = ? WHERE workspace_key IS NULL", (workspace_key,))


def _commit(connection):
    commit = getattr(connection, "commit", None)
    if commit:
        commit()


def _dialect_migration(dialect):
    if dialect == "sqlite":
        return SQLITE_PILOT_RELEASE_MIGRATION
    if dialect == "postgres":
        return POSTGRES_PILOT_RELEASE_MIGRATION
    raise MigrationError("unsupported database dialect")


def _dialect_migrations(dialect):
    if dialect == "sqlite":
        return (SQLITE_MIGRATION, SQLITE_ARTIFACT_MIGRATION, SQLITE_RETENTION_MIGRATION, SQLITE_RECOVERY_MIGRATION, SQLITE_MEMBERSHIP_MIGRATION, SQLITE_DURABLE_JOBS_MIGRATION, SQLITE_JOB_FINGERPRINT_MIGRATION, SQLITE_JOB_RETRY_MIGRATION, SQLITE_EVIDENCE_SAFETY_MIGRATION, SQLITE_PROCESSING_MONITORING_MIGRATION, SQLITE_JIRA_INTEGRATION_MIGRATION, SQLITE_JIRA_DISPATCH_MIGRATION, SQLITE_JIRA_RECONCILIATION_MIGRATION, SQLITE_SCENARIO_VALIDATION_MIGRATION, SQLITE_SECURITY_ACCEPTANCE_MIGRATION, SQLITE_RECOVERY_PERFORMANCE_MIGRATION, SQLITE_PILOT_RELEASE_MIGRATION)
    if dialect == "postgres":
        return (POSTGRES_MIGRATION, POSTGRES_ARTIFACT_MIGRATION, POSTGRES_RETENTION_MIGRATION, POSTGRES_RECOVERY_MIGRATION, POSTGRES_MEMBERSHIP_MIGRATION, POSTGRES_DURABLE_JOBS_MIGRATION, POSTGRES_JOB_FINGERPRINT_MIGRATION, POSTGRES_JOB_RETRY_MIGRATION, POSTGRES_EVIDENCE_SAFETY_MIGRATION, POSTGRES_PROCESSING_MONITORING_MIGRATION, POSTGRES_JIRA_INTEGRATION_MIGRATION, POSTGRES_JIRA_DISPATCH_MIGRATION, POSTGRES_JIRA_RECONCILIATION_MIGRATION, POSTGRES_SCENARIO_VALIDATION_MIGRATION, POSTGRES_SECURITY_ACCEPTANCE_MIGRATION, POSTGRES_RECOVERY_PERFORMANCE_MIGRATION, POSTGRES_PILOT_RELEASE_MIGRATION)
    raise MigrationError("unsupported database dialect")


def apply_migrations(connect, dialect="sqlite"):
    """Apply every immutable migration and return the current version."""
    migration = _dialect_migration(dialect)
    connection = None
    try:
        connection = connect()
        _execute(connection, "BEGIN")
        _execute(connection, "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        preview_schema_missing = not (_has_table(connection, dialect, "jira_mapping_revision")
                                     and _has_table(connection, dialect, "jira_preview_snapshot"))
        applied = {row[0] for row in _execute(connection, "SELECT version FROM schema_migrations ORDER BY version").fetchall()}
        preview_schema_backfill = preview_schema_missing and SQLITE_JIRA_INTEGRATION_MIGRATION.version in applied
        for version, name, statements in ((item.version, item.name, item.statements) for item in _dialect_migrations(dialect)):
            if version in applied:
                continue
            for statement in statements:
                if statement.startswith("ALTER TABLE") and " ADD COLUMN " in statement:
                    match = re.match(r"ALTER TABLE ([A-Za-z_]+) ADD COLUMN ([A-Za-z_]+)", statement)
                    table, column = match.groups() if match else (None, None)
                    if table and column and _has_column(connection, dialect, table, column):
                        continue
                _execute(connection, statement)
            _execute(connection, "INSERT INTO schema_migrations (version, name) VALUES (?, ?)", (version, name))
        # Version 11 was already deployed before mapping previews were added.
        # Backfill those immutable objects without changing the public schema
        # version, while fresh databases still receive them from migration 11.
        if preview_schema_backfill:
            if _has_table(connection, dialect, "jira_mapping_revision") and not _has_column(connection, dialect, "jira_mapping_revision", "request_id"):
                _execute(connection, "ALTER TABLE jira_mapping_revision ADD COLUMN request_id TEXT NOT NULL DEFAULT 'unknown'")
            preview_markers = ("jira_mapping_revision", "jira_preview_snapshot")
            preview_migration = POSTGRES_JIRA_INTEGRATION_MIGRATION if dialect == "postgres" else SQLITE_JIRA_INTEGRATION_MIGRATION
            for statement in preview_migration.statements:
                if any(marker in statement for marker in preview_markers):
                    if dialect == "postgres" and statement.startswith("CREATE TRIGGER"):
                        match = re.match(r"CREATE TRIGGER ([A-Za-z_]+)", statement)
                        if match and _execute(connection, "SELECT 1 FROM pg_trigger WHERE tgname=%s", (match.group(1),)).fetchone():
                            continue
                    _execute(connection, statement)
        _ensure_workspace_ownership(connection, dialect)
        version_now, missing = _schema_status(connection, dialect)
        if version_now != CURRENT_SCHEMA_VERSION or missing:
            raise MigrationError("database schema is incomplete")
        _commit(connection)
        return CURRENT_SCHEMA_VERSION
    except Exception as exc:
        if connection is not None:
            _rollback(connection)
        if isinstance(exc, MigrationError):
            raise
        raise MigrationError("database migration failed") from exc
    finally:
        if connection is not None:
            _close(connection)


def _schema_status(connection, dialect):
    """Return `(version, missing_tables)` without changing the database."""
    _dialect_migration(dialect)
    try:
        if dialect == "sqlite":
            tables = {row[0] for row in _execute(connection, "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            columns = {
                table: {row[1] for row in _execute(connection, f'PRAGMA table_info("{table}")').fetchall()}
                for table in tables & REQUIRED_TABLES
            }
            indexes = {
                table: {row[1] for row in _execute(connection, f'PRAGMA index_list("{table}")').fetchall()}
                for table in tables & REQUIRED_INDEXES.keys()
            }
        else:
            tables = {row[0] for row in _execute(connection, "SELECT table_name FROM information_schema.tables WHERE table_schema='public'").fetchall()}
            columns = {}
            indexes = {}
            for table in tables & REQUIRED_TABLES:
                columns[table] = {row[0] for row in _execute(connection, "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=%s", (table,)).fetchall()}
            for table in tables & REQUIRED_INDEXES.keys():
                indexes[table] = {row[0] for row in _execute(connection, "SELECT indexname FROM pg_indexes WHERE schemaname='public' AND tablename=%s", (table,)).fetchall()}
        if "schema_migrations" not in tables:
            return 0, REQUIRED_TABLES
        history_rows = [
            (row[0], row[1])
            for row in _execute(connection, "SELECT version, name FROM schema_migrations ORDER BY version").fetchall()
        ]
        history = history_rows[-1] if history_rows else None
        version = history[0] if history else 0
        missing = set(REQUIRED_TABLES - tables)
        missing.update(table for table, required in REQUIRED_COLUMNS.items() if table in tables and not required.issubset(columns.get(table, set())))
        missing.update(f"{table}.{index}" for table, required in REQUIRED_INDEXES.items() for index in required if index not in indexes.get(table, set()))
        expected_history = [(item.version, item.name) for item in _dialect_migrations(dialect)]
        if history_rows != expected_history:
            missing.add("schema_migrations.history")
        if history and history[0] == CURRENT_SCHEMA_VERSION and history[1] != _dialect_migration(dialect).name:
            missing.add("schema_migrations.name")
        return version, missing
    except Exception as exc:
        raise MigrationError("database schema validation failed") from exc


def schema_status(connect, dialect="sqlite"):
    connection = None
    try:
        connection = connect()
        return _schema_status(connection, dialect)
    finally:
        if connection is not None:
            _close(connection)


def schema_ready(connect, dialect="sqlite"):
    version, missing = schema_status(connect, dialect)
    return version == CURRENT_SCHEMA_VERSION and not missing


def migration_statements(dialect="sqlite"):
    """Expose immutable statements for inspection and migration tests."""
    return tuple(statement for migration in _dialect_migrations(dialect) for statement in migration.statements)
