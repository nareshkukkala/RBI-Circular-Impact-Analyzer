"""Optional live PostgreSQL contract tests used by CI and staging validation."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.artifacts import LocalArtifactStore
from circular_app.access import Account
from circular_app.authorization import AuthorizationContext, local_context
from circular_app.catalog import Catalog
from circular_app.delivery import JiraIntegrationService
from circular_app.memberships import MembershipStore
from circular_app.pilot import Pilot
from circular_app.sources import Store
from circular_app.security_acceptance import SecurityAcceptanceService
from circular_app.recovery_performance import RecoveryPerformanceService
from circular_app.pilot_release import PilotReleaseService
from circular_app.workflow import Workflow
from circular_app.database import PostgresStore


class PostgreSQLIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ.get("RBI_TEST_POSTGRES_URL")
        if not cls.url:
            raise unittest.SkipTest("RBI_TEST_POSTGRES_URL is not configured")

    def test_migrate_transfer_and_use_transactional_workspace(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            sqlite_path = root / "source.sqlite3"
            sqlite_store = Store(sqlite_path)
            source_id, _ = sqlite_store.save(
                "https://rbi.org.in/a", "https://rbi.org.in/a", "RBI", "text/html",
                b"<html><body>RBI circular evidence words for a deterministic integration fixture.</body></html>",
            )
            Workflow(sqlite_store)
            with sqlite_store.connect() as db, db:
                db.execute(
                    """INSERT INTO jira_creation_intent
                       (intent_id, workspace_key, snapshot_id, target_revision, site, project_key, project_id,
                        issue_type, issue_type_id, mapping_revision, assessment, assessment_revision, story_id,
                        story_revision, story_digest, marker, compliance_approval_revision, product_approval_revision,
                        actor_ref)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    ("jintent_" + "a" * 32, sqlite_store.workspace_key, "jprev_" + "1" * 32, 1,
                     "https://sandbox.atlassian.net", "PROJ", "10001", "Story", "10002", 1, 1, 1,
                     "1-1", 1, "d" * 64, "rbi-" + "e" * 32, 1, 1, "local:product"),
                )
                db.execute(
                    """INSERT INTO jira_dispatch_attempt
                       (attempt_id, intent_id, workspace_key, idempotency_key, request_fingerprint, request_id,
                        actor_ref, attempt_number)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    ("jattempt_" + "b" * 32, "jintent_" + "a" * 32, sqlite_store.workspace_key,
                     "pg-dispatch", "f" * 64, "pg-dispatch", "local:product", 1),
                )
                db.execute(
                    """INSERT INTO jira_dispatch_outcome
                       (attempt_id, workspace_key, status, issue_key, issue_url, failure_code)
                       VALUES (?, ?, 'succeeded', ?, ?, NULL)""",
                    ("jattempt_" + "b" * 32, sqlite_store.workspace_key, "PROJ-1",
                     "https://sandbox.atlassian.net/browse/PROJ-1"),
                )
                db.execute(
                    """INSERT INTO jira_dispatch_audit
                       (workspace_key, intent_id, attempt_id, story_id, event, code, request_id)
                       VALUES (?, ?, ?, ?, 'claimed', 'claimed', ?)""",
                    (sqlite_store.workspace_key, "jintent_" + "a" * 32, "jattempt_" + "b" * 32, "1-1", "pg-dispatch"),
                )
                db.execute(
                    """INSERT INTO jira_dispatch_audit
                       (workspace_key, intent_id, attempt_id, story_id, event, code, request_id)
                       VALUES (?, ?, ?, ?, 'outcome_recorded', 'succeeded', ?)""",
                    (sqlite_store.workspace_key, "jintent_" + "a" * 32, "jattempt_" + "b" * 32, "1-1", "pg-dispatch"),
                )
            Pilot(sqlite_store).record(
                {"benchmark": "b", "segment": "s", "metric": "completion", "numerator": "1", "denominator": "1"},
                "product",
            )
            security_categories = (
                ("authentication", "passed"), ("grants", "passed"), ("links", "passed"),
                ("objects", "passed"), ("exports", "passed"), ("jobs", "passed"),
                ("secrets", "passed"), ("cross_tenant", "denied"), ("audit", "denied"),
            )
            security_manifest = {
                "format": "rbi-security-acceptance-v1", "manifest_id": "pg-security", "version": 1,
                "evidence_mode": "deterministic_local", "scope": {"workspace_key": sqlite_store.workspace_key},
                "controls": [{
                    "test_id": f"pg-{category}", "control_code": f"{category}-boundary", "category": category,
                    "mandatory": True, "expected_outcome": expected, "evidence_source": "deterministic_local",
                    "owner": "security-owner", "next_action": "Review the bounded result.",
                } for category, expected in security_categories],
            }
            security_results = [{
                "test_id": control["test_id"], "control_code": control["control_code"],
                "outcome": control["expected_outcome"], "evidence_source": "deterministic_local",
                "correlation_id": f"pg-security-{index}", "actor_ref": "local:security",
                "workspace_key": sqlite_store.workspace_key, "timestamp": "2026-12-02T00:00:00Z",
                "audit_code": "access.denied" if control["expected_outcome"] == "denied" else None,
                "audit_recorded": control["expected_outcome"] == "denied", "disclosed": False,
                "owner": "security-owner", "next_action": "Review the bounded result.",
            } for index, control in enumerate(security_manifest["controls"], start=1)]
            SecurityAcceptanceService(sqlite_store).run(
                security_manifest, "security", context=local_context(
                    sqlite_store, Account("security", "compliance", ""),
                ), results=security_results,
            )
            recovery = {
                "workspace_key": sqlite_store.workspace_key, "backup_id": "pg-backup",
                "evidence_source": "deterministic_local", "status": "succeeded", "failure_injection": "passed",
                "rpo_seconds": 120, "rto_seconds": 240, "integrity": True,
                "readiness_status": "ready", "readiness_code": "service_ready",
                "operator_action": "quarterly_restore_drill", "owner": "operations-owner",
                "remediation": "Rerun the recovery drill if a target is missed.",
                "correlation_id": "pg-recovery", "measured_at": "2026-12-02T00:00:00Z",
            }
            performance = {
                "workspace_key": sqlite_store.workspace_key, "evidence_source": "deterministic_local",
                "draft_time": {"p50_seconds": 120, "p95_seconds": 240, "cohort_size": 2},
                "queue_delay": {"p50_ms": 100, "p95_ms": 200, "sample_size": 2},
                "errors": {"numerator": 0, "denominator": 2}, "retries": {"numerator": 0, "denominator": 2},
                "manual_review": {"numerator": 1, "denominator": 2},
                "scan_status": {"text": 2, "scan": 0, "other": 0},
                "correlation_id": "pg-performance", "owner": "operations-owner",
                "remediation": "Collect another representative cohort.", "measured_at": "2026-12-02T00:00:00Z",
            }
            RecoveryPerformanceService(sqlite_store).run(
                recovery, performance, context=local_context(
                    sqlite_store, Account("security", "compliance", ""),
                ),
            )
            sqlite_path.chmod(0o600)
            snapshot = root / "transfer.json"
            export_sqlite(sqlite_path, snapshot)

            postgres = PostgresStore(self.url, artifact_store=LocalArtifactStore(root / "postgres-objects"))
            import_snapshot(snapshot, postgres.connect, "postgres", postgres.artifact_store)
            self.assertTrue(postgres.schema_ready())
            self.assertEqual(postgres.get(source_id)["digest"], sqlite_store.get(source_id)["digest"])
            analyst_context = local_context(postgres, Account("analyst", "analyst", ""))
            catalog = Catalog(postgres)
            profile = catalog.save(
                "profile", {"entity": "PG entity", "product": "UPI", "owner": "Ada",
                             "classification": "Payment provider", "role": "Issuer"},
                "analyst", context=analyst_context,
            )
            updated_profile = catalog.save(
                "profile", {"entity": "PG entity", "product": "UPI", "owner": "Ada",
                             "classification": "Payment provider", "role": "Acquirer"},
                "analyst", profile["id"], profile["version"], context=analyst_context,
            )
            self.assertEqual(updated_profile["version"], 2)
            with postgres.connect() as db:
                dispatch = db.execute("SELECT status, issue_key FROM jira_dispatch_outcome").fetchone()
                security_count = db.execute("SELECT COUNT(*) FROM security_acceptance_result").fetchone()[0]
                recovery_count = db.execute("SELECT COUNT(*) FROM recovery_performance_acceptance").fetchone()[0]
            self.assertEqual((dispatch[0], dispatch[1]), ("succeeded", "PROJ-1"))
            self.assertEqual(security_count, 9)
            self.assertEqual(recovery_count, 1)
            db = postgres.connect()
            try:
                with self.assertRaises(Exception):
                    db.execute("UPDATE jira_creation_intent SET marker = ?", ("rbi-" + "0" * 32,))
                with self.assertRaises(Exception):
                    db.execute("DELETE FROM security_acceptance_result")
                with self.assertRaises(Exception):
                    db.execute("DELETE FROM recovery_performance_acceptance")
            finally:
                db.close()

            new_source_id, _ = postgres.save(
                "https://rbi.org.in/b", "https://rbi.org.in/b", "RBI", "text/html",
                b"<html><body>Second circular evidence words for a deterministic integration fixture.</body></html>",
            )
            self.assertGreater(new_source_id, source_id)
            second_version_id, _ = postgres.save(
                "https://rbi.org.in/b", "https://rbi.org.in/b", "RBI", "text/html",
                b"<html><body>Third circular evidence words for the same final URL and versioning fixture.</body></html>",
            )
            self.assertEqual(postgres.get(new_source_id)["version"], 1)
            self.assertEqual(postgres.get(second_version_id)["version"], 2)
            new_observation_id = Pilot(postgres).record(
                {"benchmark": "b2", "segment": "s", "metric": "completion", "numerator": "1", "denominator": "1"},
                "product",
            )
            self.assertGreater(new_observation_id, 1)
            workflow = Workflow(postgres)
            assessment_id = workflow.create(new_source_id, {
                "entity": "bank", "product": "upi", "owner": "compliance",
                "classification": "medium", "baseline": "baseline",
            }, "analyst")
            self.assertEqual(workflow.history(assessment_id)[0]["assessment"], assessment_id)
            self.assertEqual(workflow.scorecard(context=analyst_context)["Assessments"], 1)
            memberships = MembershipStore(postgres)
            membership = memberships.add(
                "pg-user", "https://issuer.example", "analyst", None,
                "oidc:operator", "PostgreSQL membership", "pg-add",
            )
            self.assertEqual(memberships.resolve(membership.identity_ref, membership.issuer).role, "analyst")
            membership = memberships.update(membership.id, "compliance", ["bank"], "oidc:operator", "Promoted", "pg-update")
            membership = memberships.deactivate(membership.id, "oidc:operator", "Paused", "pg-deactivate")
            self.assertIsNone(memberships.resolve(membership.identity_ref, membership.issuer))
            membership = memberships.reactivate(membership.id, "oidc:operator", "Restored", "pg-reactivate")
            self.assertEqual(memberships.resolve(membership.identity_ref, membership.issuer).role, "compliance")

            jira_env = {
                "RBI_JIRA_SANDBOX_ALLOWLIST": "https://sandbox.atlassian.net",
                "RBI_JIRA_SECRET_REFERENCE": "jira-secret-ref",
                "RBI_JIRA_CREDENTIALS_JSON": '{"email":"operator@example.test","api_token":"provider-only"}',
                "RBI_JIRA_CREDENTIAL_VERSION": "credential-v1",
            }
            jira_context = AuthorizationContext("local:product", "local", postgres.workspace_key, "product")
            jira = JiraIntegrationService(postgres, jira_env)
            saved = jira.save("https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref",
                              context=jira_context, request_id="pg-jira-save")
            self.assertEqual(saved["validation_state"], "unvalidated")
            self.assertEqual(jira.audit_history(context=jira_context)[0]["action"], "save")

    def test_pilot_release_lifecycle_persists_and_is_immutable(self):
        with TemporaryDirectory() as temp:
            postgres = PostgresStore(self.url, artifact_store=LocalArtifactStore(Path(temp) / "objects"))
            service = PilotReleaseService(postgres)
            checklist = {
                "status": "ready", "blockers": [],
                "manifest": {"manifest_id": "pg-pilot-corpus", "version": 1, "digest": "b" * 64},
                "scenarios": [{"run_id": "pg-scenario-run", "status": "passed"}],
                "security": {"status": "ready", "blockers": []},
                "recovery_performance": {"status": "ready", "blockers": []},
                "integration": {"status": "ready", "blockers": []},
                "audit": {"status": "ready", "blockers": []},
            }
            scope = {"workspace_key": postgres.workspace_key, "entities": None, "environment": "staging"}
            context = local_context(postgres, Account("compliance", "compliance", ""))
            prepared = service.prepare(
                checklist, scope, ["pg-scenario", "pg-security"], risks=[],
                rollback_criteria="Stop writes and restore the retained image.",
                context=context, request_id="pg-release-prepare",
            )
            for role in ("compliance", "product", "operations"):
                service.attest(prepared["decision_id"], role, "Attestation recorded.",
                               context=local_context(postgres, Account(role, role, "")),
                               request_id=f"pg-release-attest-{role}")
            approved = service.approve(
                prepared["decision_id"], context=local_context(postgres, Account("operations", "operations", "")),
                request_id="pg-release-approve",
            )
            rolled_back = service.rollback(
                approved["decision_id"], "Operator rollback recorded.",
                context=local_context(postgres, Account("operations", "operations", "")),
                expected_revision=2, external_write_stop=True,
                recovery_evidence={"evidence_id": "pg-release-restore"}, request_id="pg-release-rollback",
            )
            self.assertEqual(rolled_back["state"], "rolled_back")
            self.assertEqual(len(service.get(
                prepared["decision_id"], local_context(postgres, Account("operations", "operations", "")),
            )["history"]), 3)
            db = postgres.connect()
            try:
                with self.assertRaises(Exception):
                    db.execute("UPDATE pilot_release_decision SET state = 'approved'")
                with self.assertRaises(Exception):
                    db.execute("DELETE FROM pilot_release_attestation")
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
