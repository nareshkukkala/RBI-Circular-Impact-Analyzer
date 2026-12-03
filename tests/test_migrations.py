"""Versioned schema, transfer, and managed-database boundary tests."""

import json
import hashlib
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from circular_app.database import _translate_sql
from circular_app.migrations import (
    CURRENT_SCHEMA_VERSION,
    Migration,
    MigrationError,
    REQUIRED_TABLES,
    _dialect_migrations,
    apply_migrations,
    migration_statements,
    schema_ready,
)
from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.sources import Store
from circular_app.retention import RetentionPolicy, purge_workspace


class MigrationTests(unittest.TestCase):
    def test_empty_store_has_one_versioned_complete_schema(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "workspace.sqlite3"
            store = Store(path)
            with store.connect() as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                versions = [(row[0], row[1]) for row in db.execute("SELECT version, name FROM schema_migrations").fetchall()]
            self.assertTrue(REQUIRED_TABLES.issubset(tables))
            self.assertEqual(versions, [(1, "initial_transactional_schema"), (2, "protected_artifact_metadata"), (3, "retention_runs_and_events"), (4, "workspace_recovery_drills"), (5, "workspace_memberships_and_audit_history"), (6, "durable_processing_jobs"), (7, "durable_job_request_fingerprints"), (8, "durable_job_retry_lineage"), (9, "evidence_safety_provenance"), (10, "processing_monitoring_alerts"), (11, "jira_sandbox_integration_revisions"), (12, "jira_dispatch_intents_and_outcomes"), (13, "jira_reconciliation_evidence_and_decisions"), (14, "representative_scenario_validation"), (15, "security_acceptance_history"), (16, "recovery_performance_acceptance"), (17, "controlled_pilot_release_ledger")])
            self.assertTrue(store.schema_ready())

    def test_migration_retry_is_idempotent_and_legacy_rows_survive(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "legacy.sqlite3"
            with sqlite3.connect(path) as db:
                db.executescript("""
                    CREATE TABLE source (id INTEGER PRIMARY KEY, publisher TEXT NOT NULL, source_url TEXT NOT NULL,
                        final_url TEXT NOT NULL, version INTEGER NOT NULL, content_type TEXT NOT NULL,
                        digest TEXT NOT NULL UNIQUE, raw BLOB NOT NULL, title TEXT, reference TEXT,
                        publication_date TEXT, body_text TEXT NOT NULL, parse_status TEXT NOT NULL,
                        imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE (final_url, version));
                """)
                db.execute(
                    "INSERT INTO source (publisher, source_url, final_url, version, content_type, digest, raw, body_text, parse_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("RBI", "https://rbi.org.in/a", "https://rbi.org.in/a", 1, "text/html", "d" * 64, b"raw", "body", "Text available"),
                )
            path.chmod(0o600)
            store = Store(path)
            apply_migrations(store.connect, "sqlite")
            with store.connect() as db:
                row = db.execute("SELECT publisher, digest, raw, parse_result_id, parse_result_digest, parser_version, configuration_version FROM source").fetchone()
                versions = db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
                artifacts = db.execute("SELECT artifact_type, size FROM artifact ORDER BY artifact_type").fetchall()
            self.assertEqual((row["publisher"], row["digest"], row["raw"]), ("RBI", "d" * 64, b"raw"))
            self.assertTrue(row["parse_result_id"].startswith("parse_"))
            self.assertEqual(row["parse_result_digest"], hashlib.sha256(b"body").hexdigest())
            self.assertEqual((row["parser_version"], row["configuration_version"]), ("parser-v1", "processing-v1"))
            self.assertEqual(versions, CURRENT_SCHEMA_VERSION)
            self.assertEqual([(item["artifact_type"], item["size"]) for item in artifacts], [("source-original", 3), ("source-parsed", 4)])
            self.assertTrue(store.schema_ready())

    def test_v11_preview_backfill_repairs_incomplete_mapping_tables(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "partial-v11.sqlite3"
            with sqlite3.connect(path) as db:
                db.execute(
                    "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
                )
                for migration in _dialect_migrations("sqlite")[:11]:
                    for statement in migration.statements:
                        if migration.version == 11 and any(marker in statement for marker in ("jira_mapping_revision", "jira_preview_snapshot")):
                            continue
                        db.execute(statement)
                    db.execute("INSERT INTO schema_migrations (version, name) VALUES (?, ?)", (migration.version, migration.name))
                db.execute("INSERT INTO workspace_identity (singleton, key) VALUES (1, ?)", ("workspace-key",))
            path.chmod(0o600)
            store = Store(path)
            with store.connect() as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                self.assertIn("jira_mapping_revision", tables)
                self.assertIn("jira_preview_snapshot", tables)
            self.assertTrue(store.schema_ready())

    def test_supported_upgrade_preserves_all_transactional_owner_records(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "legacy.sqlite3"
            with sqlite3.connect(path) as db:
                for statement in migration_statements("sqlite"):
                    db.execute(statement)
                db.execute(
                    "INSERT INTO source (id, publisher, source_url, final_url, version, content_type, digest, raw, title, reference, publication_date, body_text, parse_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (1, "RBI", "https://rbi.org.in/a", "https://rbi.org.in/a", 1, "text/html", "e" * 64, b"raw", "Circular", "RBI/1", "2026-01-01", "body", "Text available"),
                )
                db.execute("INSERT INTO supplied_source_link VALUES (?, ?)", (1, "https://rbi.org.in/support"))
                db.execute("INSERT INTO workspace_identity VALUES (1, ?)", ("workspace-key",))
                payload = json.dumps({"source_id": 1, "approvals": [{"actor": "compliance"}], "exports": [{"kind": "report"}], "integration_attempts": [{"attempt": 1}], "audit": [{"event": "approved"}]})
                db.execute("INSERT INTO assessment_revision (assessment, revision, payload, actor, event) VALUES (?, ?, ?, ?, ?)", (7, 2, payload, "compliance", "approved"))
                db.execute("INSERT INTO catalog_revision (kind, id, version, payload, original, actor, created) VALUES (?, ?, ?, ?, ?, ?, ?)", ("profile", 3, 1, json.dumps({"name": "profile"}), None, "analyst", "2026-01-01T00:00:00+00:00"))
                db.execute("INSERT INTO pilot_observation (id, benchmark, segment, issuer, quality, track, metric, blocker, numerator, denominator, actor) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (11, "b", "s", "RBI", "text", "track", "completion", "", 1, 1, "product"))
            path.chmod(0o600)
            store = Store(path)
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT key FROM workspace_identity").fetchone()[0], "workspace-key")
                self.assertEqual(db.execute("SELECT url FROM supplied_source_link").fetchone()[0], "https://rbi.org.in/support")
                self.assertEqual(tuple(db.execute("SELECT actor, event FROM assessment_revision").fetchone()), ("compliance", "approved"))
                self.assertEqual(db.execute("SELECT actor FROM catalog_revision").fetchone()[0], "analyst")
                self.assertEqual(db.execute("SELECT id FROM pilot_observation").fetchone()[0], 11)
                self.assertEqual(json.loads(db.execute("SELECT payload FROM assessment_revision").fetchone()[0])["audit"][0]["event"], "approved")
            self.assertTrue(store.schema_ready())

    def test_failed_migration_rolls_back_and_can_retry_cleanly(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "retry.sqlite3"
            bad = Migration(1, "broken", ("CREATE TABLE partial_migration (id INTEGER)", "THIS IS NOT SQL"))
            with self.assertRaises(MigrationError):
                with patch("circular_app.migrations.SQLITE_MIGRATION", bad):
                    apply_migrations(lambda: sqlite3.connect(path), "sqlite")
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("schema_migrations", tables)
            self.assertNotIn("partial_migration", tables)
            self.assertTrue(Store(path).schema_ready())

    def test_sqlite_snapshot_round_trip_preserves_source_and_schema(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source_path = root / "source.sqlite3"
            source = Store(source_path)
            source_id, _ = source.save(
                "https://rbi.org.in/a", "https://rbi.org.in/a", "RBI", "text/html",
                b"<h1>Fixture</h1><p>Source evidence for migration.</p>",
            )
            purge_workspace(source, RetentionPolicy(30, {}), now=datetime.now(timezone.utc), dry_run=True)
            source_path.chmod(0o600)
            snapshot = root / "transfer.json"
            export_sqlite(source_path, snapshot)
            self.assertEqual(snapshot.stat().st_mode & 0o777, 0o600)
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], CURRENT_SCHEMA_VERSION)
            target_path = root / "target.sqlite3"
            target = Store(target_path)
            import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)
            with target.connect() as db:
                row = db.execute("SELECT id, digest, raw FROM source WHERE id = ?", (source_id,)).fetchone()
                retention = db.execute("SELECT status FROM retention_run").fetchone()
            self.assertEqual(row["id"], source_id)
            self.assertEqual(row["raw"], b"<h1>Fixture</h1><p>Source evidence for migration.</p>")
            self.assertEqual(retention["status"], "completed")
            legacy = json.loads(snapshot.read_text(encoding="utf-8"))
            legacy["schema_version"] = CURRENT_SCHEMA_VERSION - 1
            legacy["tables"].pop("recovery_drill")
            for table in ("source", "catalog_revision", "pilot_observation"):
                legacy["tables"][table] = [
                    {column: value for column, value in row.items() if column != "workspace_key"}
                    for row in legacy["tables"][table]
                ]
            legacy_snapshot = root / "legacy-transfer.json"
            legacy_snapshot.write_text(json.dumps(legacy), encoding="utf-8")
            legacy_snapshot.chmod(0o600)
            legacy_target = Store(root / "legacy-target.sqlite3")
            import_snapshot(legacy_snapshot, legacy_target.connect, "sqlite", legacy_target.artifact_store)
            self.assertEqual(legacy_target.get(source_id)["digest"], source.get(source_id)["digest"])
            self.assertTrue(target.schema_ready())

    def test_transfer_rejects_destructive_path_and_conflicting_rows(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source_path = root / "source.sqlite3"
            source = Store(source_path)
            source.save("https://rbi.org.in/a", "https://rbi.org.in/a", "RBI", "text/html", b"source-one")
            source_path.chmod(0o600)
            with self.assertRaises(MigrationError):
                export_sqlite(source_path, source_path)
            snapshot = root / "transfer.json"
            export_sqlite(source_path, snapshot)
            target_path = root / "target.sqlite3"
            target = Store(target_path)
            target.save("https://rbi.org.in/a", "https://rbi.org.in/a", "RBI", "text/html", b"different")
            with self.assertRaises(MigrationError):
                import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)

    def test_schema_mismatch_is_not_ready(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "workspace.sqlite3"
            store = Store(path)
            with store.connect() as db:
                db.execute("DROP TABLE pilot_observation")
            self.assertFalse(store.schema_ready())

    def test_schema_v4_upgrades_to_membership_history(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "v4.sqlite3"
            migrations = _dialect_migrations("sqlite")[:4]
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
                for migration in migrations:
                    for statement in migration.statements:
                        db.execute(statement)
                    db.execute("INSERT INTO schema_migrations (version, name) VALUES (?, ?)", (migration.version, migration.name))
                db.execute("INSERT INTO workspace_identity VALUES (1, ?)", ("v4-workspace",))
            path.chmod(0o600)
            self.assertEqual(apply_migrations(lambda: sqlite3.connect(path), "sqlite"), CURRENT_SCHEMA_VERSION)

    def test_schema_v7_upgrades_durable_jobs_to_retry_lineage(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "v7.sqlite3"
            migrations = _dialect_migrations("sqlite")[:7]
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
                for migration in migrations:
                    for statement in migration.statements:
                        db.execute(statement)
                    db.execute("INSERT INTO schema_migrations (version, name) VALUES (?, ?)", (migration.version, migration.name))
            path.chmod(0o600)
            store = Store(path)
            with store.connect() as db:
                columns = {row[1] for row in db.execute("PRAGMA table_info(durable_job)").fetchall()}
                retry_table = db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='durable_job_retry'",
                ).fetchone()
            self.assertIn("parent_job_id", columns)
            self.assertIsNotNone(retry_table)
            with store.connect() as db:
                self.assertEqual(
                    db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0],
                    CURRENT_SCHEMA_VERSION,
                )
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                indexes = {row[1] for row in db.execute("PRAGMA index_list('workspace_membership')")}
                self.assertIn("workspace_membership", tables)
                self.assertIn("membership_audit", tables)
                self.assertIn("workspace_membership_active_idx", indexes)
            self.assertTrue(schema_ready(lambda: sqlite3.connect(path), "sqlite"))

    def test_membership_history_tables_reject_direct_mutation(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "immutable.sqlite3")
            with store.connect() as db:
                db.execute(
                    "INSERT INTO workspace_membership (workspace_key, identity_ref, issuer, role, active, version, actor_ref, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (store.workspace_key, "oidc:" + "a" * 32, "issuer", "analyst", 1, 1, "operator", "reason"),
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute("UPDATE workspace_membership SET reason = ?", ("tampered",))
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute("DELETE FROM workspace_membership")

    def test_required_index_is_part_of_readiness(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3")
            with store.connect() as db:
                db.execute("DROP INDEX source_final_url_idx")
            self.assertFalse(store.schema_ready())

    def test_postgres_plan_and_sql_translation_are_explicit(self):
        statements = migration_statements("postgres")
        self.assertTrue(any("BYTEA" in statement for statement in statements))
        self.assertTrue(any("GENERATED BY DEFAULT AS IDENTITY" in statement for statement in statements))
        self.assertTrue(any("TIMESTAMPTZ" in statement for statement in statements))
        self.assertTrue(any("updated_at TIMESTAMPTZ" in statement for statement in statements))
        self.assertNotIn("BLOB", " ".join(statements))
        translated = _translate_sql("SELECT json_extract(r.payload, '$.source_id') FROM source WHERE created >= datetime('now', ?)")
        self.assertIn("(r.payload::jsonb ->> 'source_id')::integer", translated)
        self.assertIn("CURRENT_TIMESTAMP + %s::interval", translated)
        self.assertIn("EXTRACT(EPOCH FROM", _translate_sql("SELECT (julianday(MIN(r.created)) - julianday(c.created)) * 86400"))

    def test_postgres_transaction_boundary_serializes_workspace_writes(self):
        class Cursor:
            description = None
            rowcount = 0

            def __init__(self, calls):
                self.calls = calls

            def execute(self, statement, params=()):
                self.calls.append((statement, params))

            def fetchone(self):
                return None

            def fetchall(self):
                return []

        class Raw:
            def __init__(self):
                self.calls = []

            def cursor(self):
                return Cursor(self.calls)

        from circular_app.database import PostgresConnection
        raw = Raw()
        PostgresConnection(raw).execute("BEGIN IMMEDIATE")
        self.assertEqual(raw.calls, [("BEGIN", ()), ("SELECT pg_advisory_xact_lock(48172601)", ())])


if __name__ == "__main__":
    unittest.main()
