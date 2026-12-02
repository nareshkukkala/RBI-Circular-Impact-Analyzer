"""Retention policy, hold, purge, retry, and audit coverage."""

from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from circular_app.artifacts import ArtifactError, ArtifactScope, LocalArtifactStore
from circular_app.retention import RetentionError, RetentionPolicy, purge_workspace
from circular_app.sources import Store


class RetentionTests(unittest.TestCase):
    NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def save_pdf(self, store, suffix):
        return store.save(
            f"https://rbi.org.in/{suffix}", f"https://rbi.org.in/{suffix}", "RBI", "application/pdf",
            f"%PDF-1.7\nprotected deterministic evidence {suffix}\n".encode(),
        )[0]

    def age_all(self, store):
        with store.connect() as db:
            db.execute("UPDATE artifact SET created_at = ?", ("2020-01-01 00:00:00",))

    def test_expired_unreferenced_artifact_is_purged_and_referenced_artifact_is_held(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            store = Store(root / "workspace.sqlite3")
            expired_id = self.save_pdf(store, "expired")
            held_id = self.save_pdf(store, "held")
            with store.connect() as db:
                expired = db.execute("SELECT storage_key FROM artifact WHERE source_id = ?", (expired_id,)).fetchone()
            self.age_all(store)
            with store.connect() as db:
                db.execute(
                    "INSERT INTO assessment_revision (assessment, revision, payload, actor, event) VALUES (?, ?, ?, ?, ?)",
                    (4, 1, json.dumps({"source_id": expired_id, "exports": [], "jira": {}}), "analyst", "Created"),
                )
                db.execute(
                    "INSERT INTO assessment_revision (assessment, revision, payload, actor, event) VALUES (?, ?, ?, ?, ?)",
                    (4, 2, json.dumps({
                        "source_id": held_id,
                        "compliance": {"actor": "compliance"},
                        "exports": [{"type": "export_report"}],
                        "jira": {"1": {"status": "uncertain"}},
                    }), "compliance", "approved"),
                )
            result = purge_workspace(store, RetentionPolicy(30, {}), now=self.NOW)
            self.assertEqual(result["purged"], 1)
            self.assertEqual(result["protected"], 1)
            with store.connect() as db:
                remaining = db.execute("SELECT source_id FROM artifact ORDER BY source_id").fetchall()
                events = db.execute("SELECT action, reason FROM retention_event ORDER BY id").fetchall()
                run = db.execute("SELECT status, purged, protected FROM retention_run WHERE id = ?", (result["run_id"],)).fetchone()
            self.assertEqual([row["source_id"] for row in remaining], [held_id])
            self.assertEqual([event["action"] for event in events], ["deletion_started", "purged", "protected"])
            self.assertIn("active_work", events[2]["reason"])
            self.assertEqual(tuple(run), ("completed", 1, 1))
            with self.assertRaises(ArtifactError):
                store.artifact_store.get(expired["storage_key"], ArtifactScope(store.workspace_key, "source-original", source_id=expired_id))

    def test_expired_processing_alerts_follow_workspace_retention(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3")
            with store.connect() as db, db:
                db.execute(
                    "INSERT INTO processing_alert (workspace_key,alert_key,severity,component,metric,observed_value,threshold,runbook_ref,correlation_id,first_seen_at,last_seen_at,occurrences) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (store.workspace_key, "alert_" + "c" * 32, "warning", "worker", "failure_rate_percent", 25.0, 10.0,
                     "deployment/staging/RUNBOOK.md#processing-alerts", "corr-retention", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z", 1),
                )
            result = purge_workspace(store, RetentionPolicy(30, {}), now=datetime(2026, 12, 2, tzinfo=timezone.utc))
            self.assertEqual(result["alerts_purged"], 1)
            with store.connect() as db:
                self.assertIsNone(db.execute("SELECT alert_key FROM processing_alert").fetchone())

    def test_purge_is_retryable_and_idempotent(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3")
            self.save_pdf(store, "expired")
            self.age_all(store)
            first = purge_workspace(store, RetentionPolicy(30, {}), now=self.NOW)
            second = purge_workspace(store, RetentionPolicy(30, {}), now=self.NOW)
            self.assertEqual(first["purged"], 1)
            self.assertEqual(second["purged"], 0)
            self.assertEqual(second["protected"], 0)

    def test_storage_failure_is_deferred_without_removing_metadata(self):
        class FailingStore(LocalArtifactStore):
            def delete(self, key, scope, object_version=None):
                raise ArtifactError("storage unavailable")

        with TemporaryDirectory() as temp:
            object_store = FailingStore(Path(temp) / "objects")
            store = Store(Path(temp) / "workspace.sqlite3", artifact_store=object_store)
            self.save_pdf(store, "deferred")
            self.age_all(store)
            result = purge_workspace(store, RetentionPolicy(30, {}), now=self.NOW)
            self.assertEqual(result["deferred"], 1)
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM artifact").fetchone()[0], 1)
                events = db.execute("SELECT action, reason FROM retention_event ORDER BY id").fetchall()
                self.assertEqual(tuple(events[-1][0:2]), ("deferred", "object_delete_unavailable"))

    def test_policy_is_bounded_and_dry_run_does_not_delete(self):
        with self.assertRaises(RetentionError):
            RetentionPolicy.from_mapping({"default_days": 0})
        with self.assertRaises(RetentionError):
            RetentionPolicy.from_mapping({"default_days": 30, "unknown": 1})
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3")
            self.save_pdf(store, "dry-run")
            self.age_all(store)
            result = purge_workspace(store, RetentionPolicy(30, {"source-original": 10}), now=self.NOW, dry_run=True)
            self.assertEqual(result["deferred"], 1)
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM artifact").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
