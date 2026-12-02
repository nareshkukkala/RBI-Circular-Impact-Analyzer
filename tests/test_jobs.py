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

    def mark_failed(self, store, job_id, code="stage_failed", retry_count=0):
        with store.connect() as db, db:
            db.execute(
                "UPDATE durable_job SET status='failed', failure_code=?, next_action='manual_review', retry_count=? WHERE job_id=?",
                (code, retry_count, job_id),
            )
            db.execute(
                "UPDATE durable_job_stage SET status='failed', failure_code=?, retry_count=? WHERE job_id=?",
                (code, retry_count, job_id),
            )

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
                provenance = db.execute(
                    "SELECT job_id, run_id, parser_version, model_version, template_version, configuration_version, parse_result_id FROM assessment_revision WHERE assessment=? ORDER BY revision DESC LIMIT 1",
                    (assessment,),
                ).fetchone()
            self.assertEqual(revisions, 2)
            self.assertEqual(events, 1)
            self.assertEqual(tuple(provenance), (
                status["job_id"], status["run_id"], "parser-v1", "extractive",
                "obligation-draft-v1", "processing-v1", store.get(source_id)["parse_result_id"],
            ))

    def test_evidence_blocker_is_typed_on_job_and_not_retryable(self):
        from unittest.mock import patch
        from circular_app.model_provider import ModelError

        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            assessment = Workflow(store).create(source_id, {
                "entity": "bank-a", "product": "payments", "owner": "owner",
                "classification": "material", "baseline": "baseline",
            }, "analyst", context=context)
            publisher = MemoryQueuePublisher()
            service = DurableJobService(
                store, publisher=publisher,
                env={"RBI_ALLOW_LOCAL_WORKER": "1", "RBI_MODEL_ENABLED": "1",
                     "RBI_MODEL_NAME": "local-model", "RBI_MODEL_BASE_URL": "http://127.0.0.1:1"},
            )
            status, _ = service.submit(source_id, "model_proposal", context,
                                       assessment=assessment, assessment_revision=1,
                                       idempotency_key="blocked-proposal-1")
            with patch("circular_app.model_provider.generate_proposals",
                       side_effect=ModelError("model unavailable", "evidence_unavailable")):
                result = service.execute(publisher.messages[0])
            self.assertEqual(result["failure_code"], "evidence_unavailable")
            self.assertTrue(result["blocked"])
            current = service.status(status["job_id"], context)
            self.assertEqual(current["status"], "blocked")
            self.assertEqual(current["validation_state"], "blocked")
            self.assertEqual(current["blocker_code"], "evidence_unavailable")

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

    def test_parse_result_pin_change_alone_blocks_execution(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(source_id, "extraction", context, idempotency_key="stale-parse-1")
            with store.connect() as db, db:
                db.execute("UPDATE source SET parse_result_id=? WHERE id=?", ("parse_" + "a" * 32, source_id))
            result = service.execute(publisher.messages[0])
            self.assertEqual(result["failure_code"], "stale_input")
            current = service.status(status["job_id"], context)
            self.assertEqual((current["status"], current["blocker_code"]), ("blocked", "stale_input"))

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
            with store.connect() as db, db:
                db.execute(
                    "INSERT INTO processing_alert (workspace_key,alert_key,severity,component,metric,observed_value,threshold,runbook_ref,correlation_id,first_seen_at,last_seen_at,occurrences) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (store.workspace_key, "alert_" + "b" * 32, "warning", "worker", "failure_rate_percent", 25.0, 10.0,
                     "deployment/staging/RUNBOOK.md#processing-alerts", "corr-backup", "2026-12-01T00:00:00Z", "2026-12-01T00:01:00Z", 3),
                )
            snapshot = root / "workspace.json"
            export_sqlite(store.path, snapshot)
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["tables"]["durable_job"]), 1)
            target = Store(root / "target.sqlite3")
            import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)
            with target.connect() as db:
                self.assertEqual(db.execute("SELECT job_id FROM durable_job").fetchone()[0], status["job_id"])
                self.assertGreaterEqual(db.execute("SELECT COUNT(*) FROM durable_job_audit").fetchone()[0], 1)
                alert = db.execute("SELECT alert_key, occurrences FROM processing_alert").fetchone()
            self.assertEqual(tuple(alert), ("alert_" + "b" * 32, 3))
            bundle = root / "backup"
            create_backup(store.path, bundle, b"backup-authentication-key-2026")
            restore_root = root / "restore"
            restore_root.mkdir()
            restored = restore_root / "restored.sqlite3"
            restore_backup(bundle, restored, "incident_recovery", b"backup-authentication-key-2026")
            with Store(restored).connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM durable_job_stage").fetchone()[0], 1)
                self.assertGreaterEqual(db.execute("SELECT COUNT(*) FROM durable_job_audit").fetchone()[0], 1)
                restored_alert = db.execute("SELECT alert_key, occurrences FROM processing_alert").fetchone()
            self.assertEqual(tuple(restored_alert), ("alert_" + "b" * 32, 3))

    def test_backup_and_transfer_preserve_retry_lineage(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            store, context, source_id = self.make_workspace(root)
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            original, _ = service.submit(source_id, "extraction", context, idempotency_key="lineage-1")
            self.mark_failed(store, original["job_id"])
            retry_service = DurableJobService(
                store, publisher=publisher,
                env={"RBI_ALLOW_LOCAL_WORKER": "1", "RBI_PROCESS_CONFIGURATION_VERSION": "processing-v2"},
            )
            retried, _ = retry_service.retry(
                original["job_id"], context, idempotency_key="lineage-retry-1",
                configuration_version="processing-v2",
            )
            snapshot = root / "lineage.json"
            export_sqlite(store.path, snapshot)
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["tables"]["durable_job_retry"]), 1)
            target = Store(root / "lineage-target.sqlite3")
            import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)
            with target.connect() as db:
                lineage = db.execute(
                    "SELECT prior_job_id, result_job_id, mode FROM durable_job_retry",
                ).fetchone()
                parent = db.execute(
                    "SELECT parent_job_id FROM durable_job WHERE job_id=?",
                    (retried["job_id"],),
                ).fetchone()[0]
            self.assertEqual(tuple(lineage), (original["job_id"], retried["job_id"], "new_run"))
            self.assertEqual(parent, original["job_id"])
            backup = root / "lineage-backup"
            create_backup(store.path, backup, b"backup-authentication-key-2026")
            restored_root = root / "lineage-restore"
            restored_root.mkdir()
            restored_path = restored_root / "workspace.sqlite3"
            restore_backup(backup, restored_path, "incident_recovery", b"backup-authentication-key-2026")
            with Store(restored_path).connect() as db:
                restored_lineage = db.execute(
                    "SELECT prior_job_id, result_job_id, mode FROM durable_job_retry",
                ).fetchone()
            self.assertEqual(tuple(restored_lineage), (original["job_id"], retried["job_id"], "new_run"))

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
            with self.assertRaises(JobError) as conflict:
                service.retry(status["job_id"], context, idempotency_key="retry-unsupported")
            self.assertEqual(conflict.exception.code, "retry_conflict")

    def test_authorized_retry_is_idempotent_and_preserves_prior_run_history(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(source_id, "extraction", context, idempotency_key="retry-source-1")
            self.mark_failed(store, status["job_id"])
            retried, created = service.retry(status["job_id"], context, idempotency_key="retry-request-1")
            self.assertTrue(created)
            self.assertEqual(retried["job_id"], status["job_id"])
            self.assertEqual(retried["status"], "queued")
            duplicate, duplicate_created = service.retry(status["job_id"], context, idempotency_key="retry-request-1")
            self.assertFalse(duplicate_created)
            self.assertEqual(duplicate["run_id"], retried["run_id"])
            with self.assertRaises(JobError) as conflict:
                service.retry(
                    status["job_id"], context, idempotency_key="retry-request-1",
                    configuration_version="processing-v2",
                )
            self.assertEqual(conflict.exception.code, "idempotency_conflict")
            self.assertEqual(len(publisher.messages), 2)
            result = service.execute(publisher.messages[-1])
            self.assertTrue(result["completed"])
            with store.connect() as db:
                retry_rows = db.execute("SELECT COUNT(*) FROM durable_job_retry").fetchone()[0]
                audit_rows = db.execute(
                    "SELECT COUNT(*) FROM durable_job_audit WHERE job_id=? AND event='retry_requested'",
                    (status["job_id"],),
                ).fetchone()[0]
            self.assertEqual(retry_rows, 1)
            self.assertEqual(audit_rows, 1)

    def test_configuration_change_creates_linked_new_run_and_preserves_failed_run(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(source_id, "extraction", context, idempotency_key="retry-config-1")
            self.mark_failed(store, status["job_id"])
            retry_service = DurableJobService(
                store, publisher=publisher,
                env={"RBI_ALLOW_LOCAL_WORKER": "1", "RBI_PROCESS_CONFIGURATION_VERSION": "processing-v2"},
            )
            with self.assertRaises(JobError) as stale:
                retry_service.retry(
                    status["job_id"], context, idempotency_key="retry-request-old-pin",
                    configuration_version="processing-v1",
                )
            self.assertEqual(stale.exception.code, "stale_input")
            retried, created = retry_service.retry(
                status["job_id"], context, idempotency_key="retry-request-config",
            )
            self.assertTrue(created)
            self.assertNotEqual(retried["job_id"], status["job_id"])
            self.assertEqual(retried["parent_job_id"], status["job_id"])
            self.assertEqual(retried["status"], "queued")
            with store.connect() as db:
                old = db.execute("SELECT status, configuration_version FROM durable_job WHERE job_id=?", (status["job_id"],)).fetchone()
                lineage = db.execute(
                    "SELECT mode, prior_job_id, result_job_id FROM durable_job_retry WHERE request_key=?",
                    ("retry-request-config",),
                ).fetchone()
            self.assertEqual(tuple(old), ("failed", "processing-v1"))
            self.assertEqual(tuple(lineage), ("new_run", status["job_id"], retried["job_id"]))
            duplicate, duplicate_created = retry_service.retry(
                status["job_id"], context, idempotency_key="retry-request-config",
            )
            self.assertFalse(duplicate_created)
            self.assertEqual(duplicate["job_id"], retried["job_id"])
            self.assertEqual(len(publisher.messages), 2)

    def test_expired_lease_retry_republishes_exact_request_after_publication_failure(self):
        class FailRetry(MemoryQueuePublisher):
            def __init__(self):
                super().__init__()
                self.fail = False

            def publish(self, message):
                if self.fail:
                    self.fail = False
                    raise RuntimeError("queue unavailable")
                super().publish(message)

        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            current = [datetime(2026, 12, 2, tzinfo=timezone.utc)]
            publisher = FailRetry()
            service = DurableJobService(
                store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"},
                clock=lambda: current[0],
            )
            status, _ = service.submit(source_id, "extraction", context, idempotency_key="retry-expired-1")
            service.claim(publisher.messages[0], "worker-a")
            current[0] += timedelta(minutes=6)
            publisher.fail = True
            with self.assertRaises(QueuePublicationError):
                service.retry(status["job_id"], context, idempotency_key="retry-expired-request")
            retried, created = service.retry(
                status["job_id"], context, idempotency_key="retry-expired-request",
            )
            self.assertTrue(created)
            self.assertEqual(retried["status"], "queued")
            self.assertEqual(len(publisher.messages), 2)

    def test_material_source_change_creates_new_run_and_updates_old_next_action(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(source_id, "extraction", context, idempotency_key="retry-source-change-1")
            self.mark_failed(store, status["job_id"])
            with store.connect() as db, db:
                db.execute("UPDATE source SET version=2, digest=? WHERE id=?", ("e" * 64, source_id))
            retried, created = service.retry(
                status["job_id"], context, idempotency_key="retry-source-change-request",
                source_version=2, source_digest="e" * 64,
            )
            self.assertTrue(created)
            self.assertNotEqual(retried["job_id"], status["job_id"])
            self.assertEqual(retried["parent_job_id"], status["job_id"])
            old = service.status(status["job_id"], context)
            self.assertEqual(old["next_action"], "view_next_run")
            self.assertEqual(old["next_run_id"], retried["job_id"])

    def test_exhausted_retry_enters_manual_review_without_queue_publication(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(source_id, "extraction", context, idempotency_key="retry-exhausted-1", max_retries=0)
            self.mark_failed(store, status["job_id"])
            result, created = service.retry(status["job_id"], context, idempotency_key="retry-request-exhausted")
            self.assertFalse(created)
            self.assertEqual(result["next_action"], "manual_review")
            self.assertEqual(len(publisher.messages), 1)
            with store.connect() as db:
                mode = db.execute("SELECT mode FROM durable_job_retry WHERE request_key=?", ("retry-request-exhausted",)).fetchone()[0]
            self.assertEqual(mode, "manual_review")

    def test_review_revision_change_blocks_retry_as_stale(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            assessment = Workflow(store).create(source_id, {
                "entity": "bank-a", "product": "payments", "owner": "owner",
                "classification": "material", "baseline": "baseline",
            }, "analyst", context=context)
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(
                source_id, "model_proposal", context, assessment=assessment,
                assessment_revision=1, idempotency_key="retry-review-1",
            )
            Workflow(store).mutate(
                assessment, 1, "analyst", "revise",
                {"owner": "new-owner", "profile": "reviewed profile", "baseline": "reviewed baseline"},
                context=context,
            )
            self.mark_failed(store, status["job_id"])
            with self.assertRaises(JobError) as stale:
                service.retry(status["job_id"], context, idempotency_key="retry-request-stale")
            self.assertEqual(stale.exception.code, "stale_input")
            self.assertEqual(len(publisher.messages), 1)

    def test_retry_keeps_existing_reviewed_revision_unchanged(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            workflow = Workflow(store)
            assessment = workflow.create(source_id, {
                "entity": "bank-a", "product": "payments", "owner": "owner",
                "classification": "material", "baseline": "baseline",
            }, "analyst", context=context)
            workflow.mutate(
                assessment, 1, "analyst", "revise",
                {"owner": "reviewed-owner", "profile": "reviewed profile", "baseline": "reviewed baseline"},
                context=context,
            )
            before = workflow.history(assessment, context=context)[0]["data"]
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(
                source_id, "model_proposal", context, assessment=assessment,
                assessment_revision=2, idempotency_key="retry-reviewed-1",
            )
            self.mark_failed(store, status["job_id"])
            retried, created = service.retry(status["job_id"], context, idempotency_key="retry-reviewed-request")
            self.assertTrue(created)
            self.assertEqual(retried["run_id"], status["run_id"])
            after = workflow.history(assessment, context=context)[0]["data"]
            self.assertEqual(after, before)

    def test_retry_rechecks_current_entity_scope(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.make_workspace(Path(temp))
            publisher = MemoryQueuePublisher()
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"})
            status, _ = service.submit(source_id, "extraction", context, entity="bank-a", idempotency_key="retry-scope-1")
            self.mark_failed(store, status["job_id"])
            denied_context = local_context(store, Account("limited", "analyst", "", entities=("bank-b",)))
            with self.assertRaises(AuthorizationDenied):
                service.retry(status["job_id"], denied_context, idempotency_key="retry-request-denied")
            self.assertEqual(len(publisher.messages), 1)
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM durable_job_retry").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
