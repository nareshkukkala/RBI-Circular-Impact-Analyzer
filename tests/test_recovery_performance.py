"""Recovery/performance acceptance, target, transfer, and redaction coverage."""

import copy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from circular_app.access import Account
from circular_app.authorization import local_context
from circular_app.backup import create_backup, restore_backup
from circular_app.migrations import MigrationError
from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.recovery_performance import RecoveryPerformanceError, RecoveryPerformanceService
from circular_app.sources import Store


class RecoveryPerformanceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Store(self.root / "workspace.sqlite3")
        self.context = local_context(self.store, Account("compliance", "compliance", ""), request_id="rpa-test")
        self.service = RecoveryPerformanceService(self.store)

    def recovery(self, **overrides):
        value = {
            "workspace_key": self.store.workspace_key, "backup_id": "backup-fixture",
            "evidence_source": "deterministic_local", "status": "succeeded",
            "failure_injection": "passed",
            "rpo_seconds": 120, "rto_seconds": 240, "integrity": True,
            "readiness_status": "ready", "readiness_code": "service_ready",
            "operator_action": "quarterly_restore_drill", "owner": "operations-owner",
            "remediation": "Rerun the recovery drill if a target is missed.",
            "correlation_id": "recovery-correlation", "measured_at": "2026-12-02T00:00:00Z",
        }
        value.update(overrides)
        return value

    def performance(self, **overrides):
        value = {
            "workspace_key": self.store.workspace_key, "evidence_source": "deterministic_local",
            "draft_time": {"p50_seconds": 120, "p95_seconds": 240, "cohort_size": 2},
            "queue_delay": {"p50_ms": 100, "p95_ms": 200, "sample_size": 2},
            "errors": {"numerator": 0, "denominator": 2},
            "retries": {"numerator": 0, "denominator": 2},
            "manual_review": {"numerator": 1, "denominator": 2},
            "scan_status": {"text": 2, "scan": 0, "other": 0},
            "correlation_id": "performance-correlation", "owner": "operations-owner",
            "remediation": "Collect another representative cohort.", "measured_at": "2026-12-02T00:00:00Z",
        }
        value.update(overrides)
        return value

    def test_pass_records_safe_measurements_and_target_comparison(self):
        result = self.service.run(self.recovery(), self.performance(), context=self.context)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["comparison"]["status"], "ready")
        checks = {item["metric"]: item for item in result["comparison"]["checks"]}
        self.assertEqual(checks["rpo_seconds"]["status"], "pass")
        self.assertEqual(checks["rto_seconds"]["status"], "pass")
        self.assertEqual(checks["draft_p95_seconds"]["status"], "pass")
        self.assertEqual(result["performance"]["errors"], {"numerator": 0, "denominator": 2, "percent": 0.0})
        self.assertEqual(result["performance"]["manual_review"]["denominator"], 2)
        encoded = json.dumps(result)
        self.assertNotIn("source_text", encoded)
        self.assertNotIn("provider_response", encoded)
        self.assertEqual(self.service.checklist(context=self.context)["status"], "ready")

    def test_failure_target_miss_and_undersized_cohort_fail_closed_with_ownership(self):
        failed = self.service.run(
            self.recovery(status="failed", integrity=False, readiness_status="not_ready",
                          readiness_code="dependency_unavailable", failure_code="RESTORE_FAILED",
                          remediation="Repair the dependency and rerun the drill."),
            self.performance(draft_time={"p50_seconds": None, "p95_seconds": None, "cohort_size": 1}),
            context=self.context,
        )
        self.assertEqual(failed["status"], "blocked")
        codes = {item["code"] for item in failed["comparison"]["blockers"]}
        self.assertIn("RESTORE_FAILED", codes)
        self.assertIn("dependency_unavailable", codes)
        self.assertIn("evidence_incomplete", codes)
        self.assertTrue(all(item["owner"] and item["remediation"] and item["correlation_id"]
                            for item in failed["comparison"]["blockers"]))

        with self.assertRaises(RecoveryPerformanceError):
            self.service.run(self.recovery(), self.performance(evidence_source="unlabelled"), context=self.context)

    def test_target_miss_is_blocking_and_queue_manual_review_are_report_only(self):
        result = self.service.run(
            self.recovery(rpo_seconds=86_401),
            self.performance(), context=self.context,
        )
        self.assertEqual(result["status"], "blocked")
        checks = {item["metric"]: item for item in result["comparison"]["checks"]}
        self.assertEqual(checks["rpo_seconds"]["status"], "fail")
        self.assertEqual(checks["queue_delay"]["status"], "report_only")
        self.assertEqual(checks["manual_review_rate"]["status"], "report_only")

    def test_provider_evidence_is_validated_and_labelled(self):
        provider = {
            "validated": True, "evidence_id": "staging-rpa-1", "operator_ref": "ops-1",
            "issued_at": "2026-12-02T00:00:00Z", "signature": "b" * 64,
        }
        result = self.service.run(
            self.recovery(evidence_source="staging_provider", provider_evidence=provider),
            self.performance(evidence_source="staging_provider", provider_evidence=provider),
            context=self.context,
        )
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["evidence_source"], {"recovery": "staging_provider", "performance": "staging_provider"})
        self.assertEqual(result["recovery"]["provider_evidence"]["evidence_id"], "staging-rpa-1")
        with self.assertRaisesRegex(RecoveryPerformanceError, "Provider evidence"):
            self.service.run(self.recovery(evidence_source="staging_provider"), self.performance(), context=self.context)

    def test_missing_performance_uses_content_safe_monitor_fallback(self):
        result = self.service.run(self.recovery(), context=self.context)
        self.assertEqual(result["performance"]["evidence_source"], "deterministic_local")
        self.assertEqual(result["performance"]["draft_time"]["cohort_size"], 0)
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("evidence_incomplete", {item["code"] for item in result["comparison"]["blockers"]})

    def test_transfer_and_backup_preserve_acceptance_and_reject_tampering(self):
        self.service.run(self.recovery(), self.performance(), context=self.context)
        self.store.path.chmod(0o600)
        snapshot = self.root / "transfer.json"
        export_sqlite(self.store.path, snapshot)
        payload = json.loads(snapshot.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["tables"]["recovery_performance_acceptance"]), 1)
        tampered = copy.deepcopy(payload)
        tampered["tables"]["recovery_performance_acceptance"][0]["comparison"] = "{}"
        tampered_path = self.root / "tampered.json"
        tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
        tampered_path.chmod(0o600)
        with self.assertRaises(MigrationError):
            import_snapshot(tampered_path, Store(self.root / "tampered.sqlite3").connect, "sqlite")

        target = Store(self.root / "target.sqlite3")
        import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)
        target_service = RecoveryPerformanceService(target.scoped(self.store.workspace_key))
        target_context = local_context(target.scoped(self.store.workspace_key), Account("compliance", "compliance", ""))
        self.assertEqual(target_service.checklist(context=target_context)["status"], "ready")

        bundle = self.root / "backup"
        create_backup(self.store.path, bundle, b"backup-authentication-key-2026")
        restored_path = self.root / "restore" / "workspace.sqlite3"
        restore_backup(bundle, restored_path, "quarterly_restore_drill", b"backup-authentication-key-2026")
        restored = Store(restored_path).scoped(self.store.workspace_key)
        self.assertEqual(RecoveryPerformanceService(restored).checklist(
            context=local_context(restored, Account("compliance", "compliance", "")),
        )["status"], "ready")

    def test_acceptance_history_is_append_only(self):
        self.service.run(self.recovery(), self.performance(), context=self.context)
        with self.store.connect() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM recovery_performance_acceptance")


if __name__ == "__main__":
    unittest.main()
