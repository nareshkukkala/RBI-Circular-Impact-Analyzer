"""Security acceptance matrix, audit evidence, and release-gate coverage."""

import copy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from circular_app.access import Account
from circular_app.authorization import AuthorizationDenied, local_context
from circular_app.backup import create_backup, restore_backup
from circular_app.migrations import MigrationError
from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.security_acceptance import (
    SecurityAcceptanceError,
    SecurityAcceptanceService,
    validate_manifest,
)
from circular_app.sources import Store


class SecurityAcceptanceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Store(self.root / "workspace.sqlite3")
        self.context = local_context(
            self.store, Account("compliance", "compliance", ""), request_id="security-run",
        )
        self.service = SecurityAcceptanceService(self.store)

    def manifest(self, manifest_id="security-matrix", evidence_mode="deterministic_local"):
        controls = []
        for index, (category, expected) in enumerate((
            ("authentication", "passed"), ("grants", "passed"), ("links", "passed"),
            ("objects", "passed"), ("exports", "passed"), ("jobs", "passed"),
            ("secrets", "passed"), ("cross_tenant", "denied"), ("audit", "denied"),
        ), start=1):
            controls.append({
                "test_id": f"control-{index}", "control_code": f"{category}-boundary",
                "category": category, "mandatory": True, "expected_outcome": expected,
                "evidence_source": "deterministic_local", "owner": "security-owner",
                "next_action": "Review the bounded result.",
            })
        if evidence_mode == "staging_provider":
            for control in controls:
                control["evidence_source"] = "staging_provider"
        elif evidence_mode == "combined":
            controls[-1]["evidence_source"] = "staging_provider"
        return {
            "format": "rbi-security-acceptance-v1", "manifest_id": manifest_id, "version": 1,
            "evidence_mode": evidence_mode,
            "scope": {"workspace_key": self.store.workspace_key, "entities": ["Payments"]},
            "controls": controls,
        }

    def results(self, manifest):
        timestamp = "2026-12-02T00:00:00Z"
        return [
            {
                "test_id": control["test_id"], "control_code": control["control_code"],
                "outcome": control["expected_outcome"], "evidence_source": control["evidence_source"],
                "correlation_id": f"corr-{index}", "actor_ref": "local:compliance",
                "workspace_key": self.store.workspace_key, "timestamp": timestamp,
                "audit_code": "access.denied" if control["expected_outcome"] == "denied" else None,
                "audit_recorded": control["expected_outcome"] == "denied", "disclosed": False,
                "owner": "security-owner", "next_action": "Review the bounded result.",
            }
            for index, control in enumerate(manifest["controls"], start=1)
        ]

    def test_full_control_matrix_is_ready_and_content_safe(self):
        manifest = self.manifest()
        result = self.service.run(manifest, "compliance", context=self.context, results=self.results(manifest))
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["control_count"], 9)
        self.assertEqual(result["passed"], 7)
        self.assertEqual(result["denied"], 2)
        self.assertEqual(result["local_count"], 9)
        encoded = json.dumps(result, sort_keys=True)
        self.assertNotIn("password", encoded.lower())
        self.assertNotIn("request_body", encoded)
        self.assertNotIn("provider_response", encoded)
        self.assertEqual(self.service.checklist(context=self.context)["status"], "ready")

    def test_missing_and_failed_controls_block_without_false_green(self):
        manifest = self.manifest("incomplete-matrix")
        incomplete = self.service.run(manifest, "compliance", context=self.context)
        self.assertEqual(incomplete["status"], "incomplete")
        self.assertTrue(any(item["code"] in {"result_missing", "result_incomplete"}
                            for item in incomplete["blockers"]))

        failed_manifest = self.manifest("failed-matrix")
        failed_results = self.results(failed_manifest)
        failed_results[0]["outcome"] = "failed"
        failed = self.service.run(failed_manifest, "compliance", context=self.context, results=failed_results)
        self.assertEqual(failed["status"], "blocked")
        self.assertTrue(any(item["code"] == "mandatory_result_mismatch" for item in failed["blockers"]))

    def test_optional_control_can_remain_incomplete_without_unblocking_mandatory_gate(self):
        manifest = self.manifest("optional-matrix")
        manifest["controls"][-1]["mandatory"] = False
        result = self.service.run(
            manifest, "compliance", context=self.context, results=self.results(manifest)[:-1],
        )
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["incomplete"], 1)

    def test_denial_requires_safe_audit_and_disclosure_is_rejected(self):
        manifest = self.manifest("audit-matrix")
        results = self.results(manifest)
        results[-1]["audit_recorded"] = False
        with self.assertRaisesRegex(SecurityAcceptanceError, "audit evidence"):
            self.service.run(manifest, "compliance", context=self.context, results=results)

        results = self.results(manifest)
        results[0]["disclosed"] = True
        with self.assertRaisesRegex(SecurityAcceptanceError, "disclosed"):
            self.service.run(self.manifest("disclosure-matrix"), "compliance", context=self.context, results=results)

    def test_scope_revocation_and_cross_workspace_are_denied(self):
        manifest = self.manifest()
        limited = local_context(
            self.store, Account("limited", "compliance", "", frozenset({"Other"})),
        )
        with self.assertRaisesRegex(SecurityAcceptanceError, "scope"):
            self.service.run(manifest, "compliance", context=limited, results=[])
        with self.assertRaises(AuthorizationDenied):
            SecurityAcceptanceService(self.store.scoped("workspace-b")).checklist(context=self.context)

    def test_repeated_input_is_idempotent_and_conflicting_result_is_rejected(self):
        manifest = self.manifest()
        results = self.results(manifest)
        first = self.service.run(manifest, "compliance", context=self.context, results=results)
        second = self.service.run(manifest, "compliance", context=self.context, results=results)
        self.assertEqual(second["status"], first["status"])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM security_acceptance_result").fetchone()[0], 9)
        conflicting = copy.deepcopy(results)
        conflicting[0]["correlation_id"] = "different-correlation"
        with self.assertRaisesRegex(SecurityAcceptanceError, "immutable history"):
            self.service.run(manifest, "compliance", context=self.context, results=conflicting)

    def test_provider_and_combined_evidence_are_labelled(self):
        provider_manifest = self.manifest("provider-matrix", "staging_provider")
        with self.assertRaisesRegex(SecurityAcceptanceError, "validated"):
            self.service.run(provider_manifest, "compliance", context=self.context, results=self.results(provider_manifest))
        envelope = {
            "validated": True, "evidence_id": "staging-evidence-1", "operator_ref": "ops-1",
            "issued_at": "2026-12-02T00:00:00Z", "signature": "a" * 64,
        }
        accepted = self.service.run(
            provider_manifest, "compliance", context=self.context,
            results=self.results(provider_manifest), provider_evidence=envelope,
        )
        self.assertEqual(accepted["status"], "ready")
        with self.assertRaisesRegex(SecurityAcceptanceError, "local and provider"):
            validate_manifest({**self.manifest("bad-combined", "combined"),
                               "controls": self.manifest("bad-combined", "deterministic_local")["controls"]})

    def test_transfer_and_backup_preserve_immutable_security_evidence(self):
        manifest = self.manifest()
        self.service.run(manifest, "compliance", context=self.context, results=self.results(manifest))
        snapshot = self.root / "transfer.json"
        self.store.path.chmod(0o600)
        export_sqlite(self.store.path, snapshot)
        payload = json.loads(snapshot.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["tables"]["security_acceptance_manifest"]), 1)
        self.assertEqual(len(payload["tables"]["security_acceptance_result"]), 9)
        tampered = self.root / "tampered-transfer.json"
        tampered_payload = copy.deepcopy(payload)
        tampered_payload["tables"]["security_acceptance_result"][0]["result_fingerprint"] = "0" * 64
        tampered.write_text(json.dumps(tampered_payload), encoding="utf-8")
        with self.assertRaises(MigrationError):
            import_snapshot(tampered, Store(self.root / "tampered.sqlite3").connect, "sqlite")
        target = Store(self.root / "target.sqlite3")
        import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)
        target_view = target.scoped(self.store.workspace_key)
        self.assertEqual(SecurityAcceptanceService(target_view).checklist(context=local_context(
            target_view, Account("compliance", "compliance", ""),
        ))["status"], "ready")

        backup = self.root / "backup"
        create_backup(self.store.path, backup, b"k" * 32)
        restore_root = self.root / "restore"
        restored_path = restore_root / "restored.sqlite3"
        restore_backup(backup, restored_path, "incident_recovery", b"k" * 32)
        restored = Store(restored_path)
        restored_view = restored.scoped(self.store.workspace_key)
        self.assertEqual(SecurityAcceptanceService(restored_view).checklist(context=local_context(
            restored_view, Account("compliance", "compliance", ""),
        ))["status"], "ready")

    def test_security_history_is_append_only(self):
        manifest = self.manifest()
        self.service.run(manifest, "compliance", context=self.context, results=self.results(manifest))
        with self.store.connect() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE security_acceptance_manifest SET version=version+1")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM security_acceptance_result")


if __name__ == "__main__":
    unittest.main()
