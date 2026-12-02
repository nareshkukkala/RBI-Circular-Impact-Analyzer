"""Workspace backup manifest and restore-drill coverage."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from circular_app.artifacts import ArtifactScope, read_artifact, record_from_row
from circular_app.authorization import AuthorizationContext, resolve_context
from circular_app.backup import BackupError, create_backup, restore_backup
from circular_app.memberships import MembershipStore
from circular_app.sources import Store
from circular_app.scenarios import ScenarioService
from circular_app.workflow import Workflow


class BackupTests(unittest.TestCase):
    KEY = b"backup-authentication-key-2026"

    def test_backup_restores_objects_workflow_evidence_and_records_drill(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = Store(root / "source.sqlite3")
            source_id, _ = source.save(
                "https://rbi.org.in/backup", "https://rbi.org.in/backup", "RBI", "text/html",
                b"<h1>Backup fixture</h1><p>Evidence words for ownership approval export recovery verification.</p>",
            )
            with source.connect() as db, db:
                db.execute(
                    """INSERT INTO jira_creation_intent
                       (intent_id, workspace_key, snapshot_id, target_revision, site, project_key, project_id,
                        issue_type, issue_type_id, mapping_revision, assessment, assessment_revision, story_id,
                        story_revision, story_digest, marker, compliance_approval_revision, product_approval_revision,
                        actor_ref)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    ("jintent_" + "a" * 32, source.workspace_key, "jprev_" + "1" * 32, 1,
                     "https://sandbox.atlassian.net", "PROJ", "10001", "Story", "10002", 1, 1, 1,
                     "1-1", 1, "d" * 64, "rbi-" + "e" * 32, 1, 1, "local:product"),
                )
                db.execute(
                    """INSERT INTO jira_dispatch_attempt
                       (attempt_id, intent_id, workspace_key, idempotency_key, request_fingerprint, request_id,
                        actor_ref, attempt_number)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    ("jattempt_" + "b" * 32, "jintent_" + "a" * 32, source.workspace_key,
                     "backup-dispatch", "f" * 64, "backup-dispatch", "local:product", 1),
                )
                db.execute(
                    """INSERT INTO jira_dispatch_outcome
                       (attempt_id, workspace_key, status, issue_key, issue_url, failure_code)
                       VALUES (?, ?, 'succeeded', ?, ?, NULL)""",
                    ("jattempt_" + "b" * 32, source.workspace_key, "PROJ-1",
                     "https://sandbox.atlassian.net/browse/PROJ-1"),
                )
                db.execute(
                    """INSERT INTO jira_dispatch_audit
                       (workspace_key, intent_id, attempt_id, story_id, event, code, request_id)
                       VALUES (?, ?, ?, ?, 'claimed', 'claimed', ?)""",
                    (source.workspace_key, "jintent_" + "a" * 32, "jattempt_" + "b" * 32, "1-1", "backup-dispatch"),
                )
                db.execute(
                    """INSERT INTO jira_reconciliation_evidence
                       (evidence_id, workspace_key, intent_id, attempt_id, status, evidence_code,
                        issue_key, issue_url, actor_ref, request_id)
                       VALUES (?, ?, ?, ?, 'succeeded', 'unique_match', ?, ?, ?, ?)""",
                    ("revidence_" + "c" * 32, source.workspace_key, "jintent_" + "a" * 32,
                     "jattempt_" + "b" * 32, "PROJ-1", "https://sandbox.atlassian.net/browse/PROJ-1",
                     "local:product", "backup-reconcile"),
                )
                db.execute(
                    """INSERT INTO jira_reconciliation_decision
                       (decision_id, workspace_key, intent_id, attempt_id, decision, rationale, actor_ref, request_id)
                       VALUES (?, ?, ?, ?, 'hold', ?, ?, ?)""",
                    ("rdecision_" + "d" * 32, source.workspace_key, "jintent_" + "a" * 32,
                     "jattempt_" + "b" * 32, "Provider evidence retained for review.",
                     "local:product", "backup-decision"),
                )
                db.execute(
                    """INSERT INTO jira_dispatch_audit
                       (workspace_key, intent_id, attempt_id, story_id, event, code, request_id)
                       VALUES (?, ?, ?, ?, 'outcome_recorded', 'succeeded', ?)""",
                    (source.workspace_key, "jintent_" + "a" * 32, "jattempt_" + "b" * 32, "1-1", "backup-dispatch"),
                )
            workflow = Workflow(source)
            memberships = MembershipStore(source)
            membership = memberships.add(
                "backup-user", "https://issuer.example", "analyst", None,
                "oidc:operator", "Backup fixture membership", "backup-request",
            )
            context = resolve_context(source, membership.identity_ref, "https://issuer.example", source.workspace_key, "bank-a")
            assessment = workflow.create(source_id, {
                "entity": "bank-a", "product": "payments", "owner": "owner",
                "classification": "material", "baseline": "baseline",
            }, "analyst", context=context)
            scenario_manifest = {
                "format": "rbi-representative-scenarios-v1", "manifest_id": "backup-corpus", "version": 1,
                "coverage": [
                    "rbi", "npci", "negative_applicability", "amendments", "dates", "scans", "tables",
                    "missing_annexures", "conflicts", "invalid_citations", "unavailable_documents", "inadequate_evidence",
                ],
                "scenarios": [
                    {"scenario_id": "pass", "kind": "representative_pass", "expected_outcome": "incomplete",
                     "issuer": "RBI", "assessment": 99, "revision": 1, "source_id": source_id, "coverage": ["rbi"]},
                    {"scenario_id": "abstain", "kind": "abstention_case", "expected_outcome": "incomplete",
                     "issuer": "NPCI", "expected_blocker_codes": ["assessment_unavailable"], "assessment": 98, "revision": 1, "source_id": source_id, "coverage": ["npci", "scans", "tables", "missing_annexures", "conflicts", "invalid_citations"]},
                    {"scenario_id": "unsupported", "kind": "unsupported_claim", "expected_outcome": "incomplete",
                     "expected_blocker_codes": ["assessment_unavailable"], "assessment": 97, "revision": 1, "source_id": source_id, "coverage": ["unavailable_documents", "inadequate_evidence"]},
                    {"scenario_id": "incomplete", "kind": "incomplete_run", "expected_outcome": "incomplete",
                     "assessment": 96, "revision": 1, "source_id": source_id, "coverage": ["negative_applicability", "amendments", "dates"]},
                ],
            }
            scenario_context = AuthorizationContext("local:compliance", "local", source.workspace_key, "compliance")
            ScenarioService(source).run(scenario_manifest, "compliance", context=scenario_context)
            membership = memberships.update(membership.id, "analyst", ["bank-a"], "oidc:operator", "Scope narrowed", "backup-update")
            membership = memberships.deactivate(membership.id, "oidc:operator", "Temporary pause", "backup-deactivate")
            membership = memberships.reactivate(membership.id, "oidc:operator", "Restored for drill", "backup-reactivate")
            context = resolve_context(source, membership.identity_ref, "https://issuer.example", source.workspace_key, "bank-a")
            with source.connect() as db:
                row = db.execute("SELECT * FROM artifact WHERE source_id = ?", (source_id,)).fetchone()
                original = read_artifact(source.artifact_store, record_from_row(row), ArtifactScope(source.workspace_key, "source-original", source_id=source_id))
            bundle = root / "backup"
            result = create_backup(source.path, bundle, self.KEY)
            self.assertTrue(result["backup_id"].startswith("backup-"))
            self.assertEqual(bundle.stat().st_mode & 0o777, 0o700)
            self.assertEqual((bundle / "workspace.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual((bundle / "manifest.json").stat().st_mode & 0o777, 0o600)
            manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["table_counts"]["assessment_revision"], 1)
            self.assertEqual(manifest["table_counts"]["workspace_membership"], 4)
            self.assertEqual(manifest["table_counts"]["membership_audit"], 4)
            self.assertEqual(manifest["table_counts"]["jira_creation_intent"], 1)
            self.assertEqual(manifest["table_counts"]["jira_dispatch_outcome"], 1)
            self.assertEqual(manifest["table_counts"]["jira_reconciliation_evidence"], 1)
            self.assertEqual(manifest["table_counts"]["jira_reconciliation_decision"], 1)
            self.assertEqual(manifest["table_counts"]["scenario_manifest"], 1)
            self.assertEqual(manifest["table_counts"]["scenario_run"], 4)
            self.assertEqual(manifest["assessments"][0]["source_id"], source_id)
            restore_root = root / "restore-target"
            restore_root.mkdir()
            restored = restore_backup(bundle, restore_root / "restored.sqlite3", "quarterly_restore_drill", self.KEY)
            self.assertEqual(restored["status"], "succeeded")
            target = Store(restore_root / "restored.sqlite3")
            with target.connect() as db:
                source_row = db.execute("SELECT id, version, digest FROM source WHERE id = ?", (source_id,)).fetchone()
                drill = db.execute("SELECT status, integrity, rpo_seconds, rto_seconds, operator_action FROM recovery_drill").fetchone()
                restored_membership = db.execute("SELECT identity_ref, role FROM workspace_membership WHERE id = ?", (membership.id,)).fetchone()
                restored_history = db.execute("SELECT COUNT(*) FROM workspace_membership WHERE identity_ref = ?", (membership.identity_ref,)).fetchone()[0]
                restored_dispatch = db.execute("SELECT status, issue_key FROM jira_dispatch_outcome").fetchone()
                restored_evidence = db.execute("SELECT status, evidence_code, issue_key FROM jira_reconciliation_evidence").fetchone()
                restored_decision = db.execute("SELECT decision, rationale FROM jira_reconciliation_decision").fetchone()
                restored_scenarios = db.execute("SELECT COUNT(*) FROM scenario_run").fetchone()[0]
            self.assertEqual(tuple(source_row), (source_id, 1, source.get(source_id, context=context)["digest"]))
            self.assertEqual(drill["status"], "succeeded")
            self.assertEqual(drill["integrity"], 1)
            self.assertEqual(drill["operator_action"], "quarterly_restore_drill")
            self.assertEqual(tuple(restored_membership), (membership.identity_ref, "analyst"))
            self.assertEqual(restored_history, 4)
            self.assertEqual(tuple(restored_dispatch), ("succeeded", "PROJ-1"))
            self.assertEqual(tuple(restored_evidence), ("succeeded", "unique_match", "PROJ-1"))
            self.assertEqual(tuple(restored_decision), ("hold", "Provider evidence retained for review."))
            self.assertEqual(restored_scenarios, 4)
            with target.connect() as db:
                restored_row = db.execute("SELECT * FROM artifact WHERE source_id = ?", (source_id,)).fetchone()
            self.assertEqual(read_artifact(target.artifact_store, record_from_row(restored_row), ArtifactScope(target.workspace_key, "source-original", source_id=source_id)), original)

    def test_modified_manifest_and_nonempty_target_fail_closed(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = Store(root / "source.sqlite3")
            source.save("https://rbi.org.in/backup", "https://rbi.org.in/backup", "RBI", "text/html", b"backup evidence words")
            bundle = root / "backup"
            create_backup(source.path, bundle, self.KEY)
            manifest_path = bundle / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["workspace_key"] = "tampered"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            manifest_path.chmod(0o600)
            with self.assertRaises(BackupError):
                restore_backup(bundle, root / "rejected.sqlite3", "incident_recovery", self.KEY)
            existing = root / "existing.sqlite3"
            existing.write_bytes(b"do not overwrite")
            with self.assertRaises(BackupError):
                restore_backup(bundle, existing, "incident_recovery", self.KEY)

    def test_backup_selects_only_the_requested_workspace(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            shared = Store(root / "shared.sqlite3")
            other = shared.scoped("workspace-b")
            shared.save("https://rbi.org.in/a", "https://rbi.org.in/a", "RBI", "text/html", b"workspace a")
            other.save("https://rbi.org.in/b", "https://rbi.org.in/b", "RBI", "text/html", b"workspace b")
            bundle = root / "backup-b"
            result = create_backup(shared.path, bundle, self.KEY, workspace_key="workspace-b")
            self.assertEqual(result["workspace_key"], "workspace-b")
            self.assertEqual(result["table_counts"]["source"], 1)
            snapshot = json.loads((bundle / "workspace.json").read_text(encoding="utf-8"))
            self.assertEqual(snapshot["tables"]["source"][0]["workspace_key"], "workspace-b")


if __name__ == "__main__":
    unittest.main()
