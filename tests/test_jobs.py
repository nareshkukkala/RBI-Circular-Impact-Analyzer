"""Durable processing job lifecycle, authorization, recovery, and transfer coverage."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from circular_app.access import Account
from circular_app.authorization import AuthorizationDenied, local_context
from circular_app.backup import create_backup, restore_backup
from circular_app.jobs import DurableJobService, JobError, MemoryQueuePublisher, QueuePublicationError
from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.sources import Store
from circular_app.workflow import Workflow


class JobTests(unittest.TestCase):
    def make_workspace(self, root):
        store = Store(root / "workspace.sqlite3")
        context = local_context(store, Account("analyst", "analyst", ""), request_id="job-test")
        source_id, _ = store.save(
            "https://rbi.org.in/job", "https://rbi.org.in/job", "RBI", "text/html",
            b"<p>Payment providers shall report transactions and retain evidence for review.</p>",
            context=context,
        )
        return store, context, source_id

    def test_submission_commits_before_publication_and_message_is_reference_only(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, created = service.submit(source_id, "extraction", context, idempotency_key="accepted-1", correlation_id="request-1")
            self.assertTrue(created)
            self.assertEqual(status["status"], "queued")
            self.assertEqual(set(publisher.messages[0]), {"job_id", "run_id", "workspace_key", "stage", "idempotency_key"})
            self.assertNotIn("source_text", publisher.messages[0])
            safe = service.status(status["job_id"], context)
            self.assertNotIn("source_digest", safe)
            self.assertIn("progress", safe)
            duplicate, was_created = service.submit(source_id, "extraction", context, idempotency_key="accepted-1")
            self.assertFalse(was_created)
            self.assertEqual(duplicate["job_id"], status["job_id"])
            self.assertEqual(len(publisher.messages), 1)

    def test_worker_completes_idempotently_and_preserves_single_audit_event(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            assessment = Workflow(store).create(source_id, {
                "entity": "bank-a", "product": "payments", "owner": "owner",
                "classification": "material", "baseline": "baseline",
            }, "analyst", context=context)
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(source_id, "model_proposal", context, assessment=assessment,
                                       assessment_revision=1, idempotency_key="proposal-1")
            first = service.execute(publisher.messages[0])
            second = service.execute(publisher.messages[0])
            self.assertTrue(first["completed"])
            self.assertTrue(second["completed"])
            with store.connect() as db:
                revisions = db.execute("SELECT COUNT(*) FROM assessment_revision WHERE assessment=?", (assessment,)).fetchone()[0]
                events = db.execute("SELECT COUNT(*) FROM durable_job_audit WHERE job_id=? AND event='stage_completed'", (status["job_id"],)).fetchone()[0]
            self.assertEqual(revisions, 2)
            self.assertEqual(events, 1)

    def test_stale_pin_blocks_without_fallback_and_cross_workspace_status_is_generic(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            store, context, source_id = self.make_workspace(root)
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(source_id, "extraction", context, idempotency_key="stale-1")
            with store.connect() as db, db:
                db.execute("UPDATE source SET digest=? WHERE id=?", ("f" * 64, source_id))
            result = service.execute(publisher.messages[0])
            self.assertEqual(result["failure_code"], "stale_input")
            self.assertEqual(service.status(status["job_id"], context)["status"], "blocked")
            other = store.scoped("workspace-b")
            other_context = local_context(other, Account("analyst", "analyst", ""))
            with self.assertRaises(AuthorizationDenied) as denied:
                DurableJobService(other).status(status["job_id"], other_context)
            self.assertEqual(denied.exception.code, "access_denied")

    def test_expired_lease_is_recovered_and_completed_stage_is_not_replaced(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            current = [datetime(2026, 12, 2, tzinfo=timezone.utc)]
            clock = lambda: current[0]
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"}, clock=clock)
            status, _ = service.submit(source_id, "extraction", context, idempotency_key="restart-1")
            claimed = service.claim(publisher.messages[0], "worker-a")
            self.assertTrue(claimed["claimed"])
            current[0] += timedelta(minutes=6)
            self.assertEqual(service.recover_expired(), 1)
            self.assertTrue(service.execute(publisher.messages[0])["completed"])
            self.assertEqual(service.status(status["job_id"], context)["stages"][0]["attempts"], 2)

    def test_backup_and_transfer_preserve_durable_job_state(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            store, context, source_id = self.make_workspace(root)
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(source_id, "extraction", context, idempotency_key="backup-1")
            snapshot = root / "workspace.json"
            export_sqlite(store.path, snapshot)
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["tables"]["durable_job"]), 1)
            target = Store(root / "target.sqlite3")
            import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)
            with target.connect() as db:
                self.assertEqual(db.execute("SELECT job_id FROM durable_job").fetchone()[0], status["job_id"])
                self.assertGreaterEqual(db.execute("SELECT COUNT(*) FROM durable_job_audit").fetchone()[0], 1)
            bundle = root / "backup"
            create_backup(store.path, bundle, b"backup-authentication-key-2026")
            restore_root = root / "restore"
            restore_root.mkdir()
            restored = restore_root / "restored.sqlite3"
            restore_backup(bundle, restored, "incident_recovery", b"backup-authentication-key-2026")
            with Store(restored).connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM durable_job_stage").fetchone()[0], 1)
                self.assertGreaterEqual(db.execute("SELECT COUNT(*) FROM durable_job_audit").fetchone()[0], 1)

    def test_failed_publication_can_be_republished_for_same_request(self):
        class FailOnce:
            def __init__(self):
                self.messages = []
                self.failed = False

            def publish(self, message):
                if not self.failed:
                    self.failed = True
                    raise RuntimeError("queue unavailable")
                self.messages.append(dict(message))

        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            publisher = FailOnce()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            with self.assertRaises(QueuePublicationError):
                service.submit(source_id, "extraction", context, idempotency_key="republish-1")
            status, created = service.submit(source_id, "extraction", context, idempotency_key="republish-1")
            self.assertTrue(created)
            self.assertEqual(status["status"], "queued")
            self.assertEqual(len(publisher.messages), 1)

    def test_idempotency_fingerprint_and_managed_queue_boundaries(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            service = DurableJobService(store, publisher=MemoryQueuePublisher(), env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            service.submit(source_id, "extraction", context, idempotency_key="fingerprint-1")
            with self.assertRaises(JobError) as conflict:
                service.submit(source_id, "ocr", context, idempotency_key="fingerprint-1")
            self.assertEqual(conflict.exception.code, "idempotency_conflict")
            with self.assertRaises(JobError) as unavailable:
                DurableJobService(store, env={"RBI_ENVIRONMENT": "staging"})
            self.assertEqual(unavailable.exception.code, "queue_unavailable")
            DurableJobService(store, publisher=MemoryQueuePublisher(), env={"RBI_ENVIRONMENT": "staging"})

    def test_ocr_rejects_non_pdf_and_reports_terminal_failure(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(source_id, "ocr", context, idempotency_key="ocr-html-1")
            result = service.execute(publisher.messages[0])
            self.assertTrue(result["terminal"])
            self.assertEqual(result["failure_code"], "unsupported_content_type")
            self.assertEqual(service.status(status["job_id"], context)["status"], "failed")


if __name__ == "__main__":
    unittest.main()
