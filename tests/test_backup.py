"""Workspace backup manifest and restore-drill coverage."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from circular_app.artifacts import ArtifactScope, read_artifact, record_from_row
from circular_app.authorization import resolve_context
from circular_app.backup import BackupError, create_backup, restore_backup
from circular_app.memberships import MembershipStore
from circular_app.sources import Store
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
            self.assertEqual(tuple(source_row), (source_id, 1, source.get(source_id, context=context)["digest"]))
            self.assertEqual(drill["status"], "succeeded")
            self.assertEqual(drill["integrity"], 1)
            self.assertEqual(drill["operator_action"], "quarterly_restore_drill")
            self.assertEqual(tuple(restored_membership), (membership.identity_ref, "analyst"))
            self.assertEqual(restored_history, 4)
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
