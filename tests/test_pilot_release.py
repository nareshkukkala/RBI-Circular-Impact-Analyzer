"""Controlled pilot release decision, exception, and preservation coverage."""

import copy
from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from circular_app.access import Account
from circular_app.authorization import AuthorizationDenied, local_context
from circular_app.__main__ import application
from circular_app.backup import create_backup, restore_backup
from circular_app.migrations import MigrationError
from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.pilot_release import PilotReleaseError, PilotReleaseService
from circular_app.sources import Store


class PilotReleaseTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Store(self.root / "workspace.sqlite3")
        self.service = PilotReleaseService(self.store)

    def context(self, role):
        return local_context(self.store, Account(role, role, ""))

    def checklist(self, **overrides):
        value = {
            "status": "ready",
            "blockers": [],
            "security": {"status": "ready", "blockers": []},
            "recovery_performance": {"status": "ready", "blockers": []},
            "integration": {"status": "ready", "blockers": []},
            "audit": {"status": "ready", "blockers": []},
        }
        value.update(overrides)
        return value

    def prepare(self, checklist=None, request_id="prepare-1", **kwargs):
        return self.service.prepare(
            checklist or self.checklist(),
            {"workspace_key": self.store.workspace_key, "entities": None, "environment": "staging"},
            ["scenario-evidence", "security-evidence", "recovery-evidence", "integration-evidence", "audit-evidence"],
            risks=[{"code": "pilot-risk", "owner": "operations", "treatment": "monitor"}],
            rollback_criteria="Stop external writes and restore the retained image.",
            context=self.context("compliance"), request_id=request_id, **kwargs,
        )

    def test_approval_ready_requires_sequential_authenticated_attestations(self):
        prepared = self.prepare()
        with self.assertRaisesRegex(PilotReleaseError, "order"):
            self.service.attest(prepared["decision_id"], "operations", "I accept the evidence.",
                                context=self.context("operations"))
        for role in ("compliance", "product", "operations"):
            prepared = self.service.attest(
                prepared["decision_id"], role, f"{role} accepts the bounded evidence.",
                context=self.context(role), request_id=f"attest-{role}",
            )
        approved = self.service.approve(
            prepared["decision_id"], checklist=self.checklist(), context=self.context("operations"),
            expected_revision=1, request_id="approve-1",
        )
        self.assertEqual(approved["state"], "approved")
        self.assertEqual([item["role"] for item in approved["attestations"]],
                         ["compliance", "product", "operations"])
        self.assertEqual(len(approved["history"]), 2)
        self.assertEqual(
            self.service.approve(prepared["decision_id"], context=self.context("operations"))["state"],
            "approved",
        )

    def test_blocked_release_needs_valid_unexpired_exception(self):
        blocked = self.checklist(
            status="blocked",
            blockers=["security_failed"],
            security={"status": "blocked", "blockers":[{"code": "security_failed"}]},
        )
        prepared = self.prepare(blocked, "prepare-blocked")
        with self.assertRaisesRegex(PilotReleaseError, "blocked"):
            self.service.approve(prepared["decision_id"], context=self.context("operations"))
        exception = {
            "blocker_code": "security_failed", "owner_ref": "local:compliance", "owner_role": "compliance",
            "rationale": "The gap is bounded for this pilot.",
            "compensating_control": "Operations reviews every pilot handoff.",
            "risk_treatment": "Limit scope and monitor the evidence boundary.",
            "expires_at": "2099-01-01T00:00:00Z",
            "rollback_criteria": "Stop the pilot if the control fails again.",
            "correlation_id": "exception-correlation",
        }
        prepared = self.service.record_exception(
            prepared["decision_id"], exception, context=self.context("compliance"), request_id="exception-1",
        )
        for role in ("compliance", "product", "operations"):
            prepared = self.service.attest(
                prepared["decision_id"], role, "Attestation recorded.",
                context=self.context(role), request_id=f"blocked-attest-{role}",
            )
        approved = self.service.approve(prepared["decision_id"], context=self.context("operations"))
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(approved["exceptions"][0]["blocker_code"], "security_failed")

    def test_operational_changes_record_stop_evidence_and_reject_stale_revision(self):
        prepared = self.prepare()
        rejected = self.service.reject(
            prepared["decision_id"], "The pilot evidence is not ready.",
            context=self.context("operations"), expected_revision=1, request_id="reject-1",
        )
        self.assertEqual(rejected["state"], "rejected")
        with self.assertRaisesRegex(PilotReleaseError, "stale"):
            self.service.rollback(
                prepared["decision_id"], "Rollback after rejection.",
                context=self.context("operations"), expected_revision=1,
                external_write_stop=True, recovery_evidence={"evidence_id": "restore-1"},
            )
        approved = self.prepare(request_id="prepare-approved")
        for role in ("compliance", "product", "operations"):
            approved = self.service.attest(
                approved["decision_id"], role, "Attestation recorded.",
                context=self.context(role), request_id=f"approved-attest-{role}",
            )
        approved = self.service.approve(approved["decision_id"], context=self.context("operations"),
                                        request_id="approve-approved")
        rolled_back = self.service.rollback(
            approved["decision_id"], "Operator rollback recorded.",
            context=self.context("operations"), expected_revision=2,
            external_write_stop=True, recovery_evidence={"evidence_id": "restore-2"},
            request_id="rollback-approved",
        )
        self.assertEqual(rolled_back["state"], "rolled_back")

    def test_cross_scope_tamper_and_backup_transfer_are_rejected_or_preserved(self):
        prepared = self.prepare()
        self.store.path.chmod(0o600)
        snapshot = self.root / "transfer.json"
        export_sqlite(self.store.path, snapshot)
        payload = json.loads(snapshot.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["tables"]["pilot_release_decision"]), 1)
        tampered = copy.deepcopy(payload)
        tampered["tables"]["pilot_release_decision"][0]["scope"] = json.dumps({
            "workspace_key": "other-workspace", "entities": None, "environment": "staging",
        })
        bad = self.root / "tampered.json"
        bad.write_text(json.dumps(tampered), encoding="utf-8")
        bad.chmod(0o600)
        with self.assertRaises(MigrationError):
            import_sqlite = import_snapshot(
                bad, Store(self.root / "tampered.sqlite3").connect, "sqlite",
            )
        target = Store(self.root / "target.sqlite3")
        import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)
        target_view = target.scoped(self.store.workspace_key)
        self.assertEqual(
            PilotReleaseService(target_view).get(
                prepared["decision_id"], local_context(target_view, Account("operations", "operations", "")),
            )["state"],
            "prepared",
        )
        with self.assertRaises(AuthorizationDenied):
            PilotReleaseService(self.store.scoped("other-workspace")).get(
                prepared["decision_id"], self.context("operations"),
            )
        backup = self.root / "backup"
        create_backup(self.store.path, backup, b"pilot-release-backup-key")
        restored_path = self.root / "restored" / "workspace.sqlite3"
        restore_backup(backup, restored_path, "incident_recovery", b"pilot-release-backup-key")
        restored = Store(restored_path).scoped(self.store.workspace_key)
        self.assertEqual(
            PilotReleaseService(restored).get(
                prepared["decision_id"], local_context(restored, Account("operations", "operations", "")),
            )["state"],
            "prepared",
        )

    def test_history_is_append_only_and_sensitive_fields_are_rejected(self):
        prepared = self.prepare()
        with self.store.connect() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE pilot_release_decision SET state='approved'")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM pilot_release_decision")
        with self.assertRaisesRegex(PilotReleaseError, "protected"):
            self.prepare(self.checklist(note={"request_body": "secret"}), "leak-prepare")

    def test_protected_route_records_sequential_attestations_and_approval(self):
        accounts = [
            Account("compliance", "compliance", "compliance-password"),
            Account("product", "product", "product-password"),
            Account("operations", "operations", "operations-password"),
        ]
        app = application(self.store, "unused", named_accounts=accounts)

        def request(account, path, method="GET", fields=None):
            env = {}
            setup_testing_defaults(env)
            body = urlencode(fields or {}).encode()
            env.update(PATH_INFO=path, REQUEST_METHOD=method, CONTENT_LENGTH=str(len(body)),
                       CONTENT_TYPE="application/x-www-form-urlencoded", wsgi_input=None)
            env["wsgi.input"] = BytesIO(body)
            env["HTTP_AUTHORIZATION"] = "Basic " + b64encode(account.encode()).decode()
            response = {}
            chunks = app(env, lambda status, headers: response.update(
                status=int(status.split()[0]), headers=dict(headers),
            ))
            return response, b"".join(chunks)

        response, page = request("compliance:compliance-password", "/")
        self.assertEqual(response["status"], 200)
        token = re.search(rb'name="token" value="([^"]+)"', page).group(1).decode()
        release_checklist = json.dumps(self.checklist(), separators=(",", ":"))
        scope = json.dumps({"workspace_key": self.store.workspace_key, "entities": None, "environment": "staging"})
        evidence = json.dumps(["scenario", "security", "recovery", "integration", "audit"])
        base = {
            "token": token, "release_action": "prepare", "release_checklist": release_checklist,
            "release_scope": scope, "release_evidence": evidence, "release_risks": "[]",
            "rollback_criteria": "Stop writes and restore the retained image.",
        }
        response, _ = request("compliance:compliance-password", "/pilot/release-checklist", "POST", base)
        self.assertEqual(response["status"], 303)
        decision = self.service.latest(context=self.context("compliance"))
        for role, account in (("compliance", "compliance:compliance-password"),
                              ("product", "product:product-password"),
                              ("operations", "operations:operations-password")):
            response, _ = request(account, "/pilot/release-checklist", "POST", {
                "token": token, "release_action": "attest", "decision_id": decision["decision_id"],
                "attestation_role": role, "rationale": "Authenticated role acceptance.",
            })
            self.assertEqual(response["status"], 303)
        response, _ = request("operations:operations-password", "/pilot/release-checklist", "POST", {
            "token": token, "release_action": "approve", "decision_id": decision["decision_id"],
            "expected_revision": "1",
        })
        self.assertEqual(response["status"], 303)
        self.assertEqual(self.service.latest(context=self.context("operations"))["state"], "approved")


if __name__ == "__main__":
    unittest.main()
