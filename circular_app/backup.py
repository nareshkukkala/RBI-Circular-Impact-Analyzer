"""Portable workspace backups, restore verification, and recovery-drill evidence."""

from contextlib import closing
from datetime import datetime, timezone
import argparse
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from time import monotonic

from .migrations import CURRENT_SCHEMA_VERSION
from .artifacts import ArtifactScope, read_artifact, record_from_row
from .migrations.transfer import export_sqlite, import_snapshot
from .secrets import ManagedSecretError, required_value, require_contract
from .sources import Store


FORMAT = "rbi-workspace-backup-v1"
SAFE_ACTIONS = frozenset({"quarterly_restore_drill", "incident_recovery", "migration_rehearsal", "scheduled_restore_drill"})


class BackupError(RuntimeError):
    """A backup or restore cannot be trusted or completed safely."""

    code = "BACKUP_FAILED"


def _utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_directory(path, create=False):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink():
        raise BackupError("backup path must be an absolute non-symlink path")
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists() or not path.is_dir():
        raise BackupError("backup path is unavailable")
    path.chmod(0o700)
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise BackupError("backup directory permissions are unsafe")
    return path


def _safe_file(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise BackupError("backup file permissions are unsafe")
    return path


def _write_private(path, payload):
    path = Path(path)
    temp_path = None
    try:
        fd, name = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
        temp_path = Path(name)
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
        temp_path = None
    except OSError as exc:
        raise BackupError("backup write failed") from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _json_safe(value):
    if isinstance(value, bytes):
        return {"__bytes__": base64.b64encode(value).decode("ascii")}
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _table_hashes(tables):
    return {
        name: hashlib.sha256(json.dumps(_json_safe(rows), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        for name, rows in tables.items()
    }


def _decode_snapshot_bytes(value):
    if not isinstance(value, dict) or set(value) != {"__bytes__"}:
        raise BackupError("backup binary field is invalid")
    try:
        return base64.b64decode(value["__bytes__"], validate=True)
    except (TypeError, ValueError) as exc:
        raise BackupError("backup binary field is invalid") from exc


def _manifest_bytes(manifest):
    return json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _signature(manifest, hmac_key):
    if not isinstance(hmac_key, bytes) or len(hmac_key) < 16:
        raise BackupError("an external backup authentication key is required")
    return hmac.new(hmac_key, _manifest_bytes(manifest), hashlib.sha256).hexdigest()


def managed_hmac_key(env=None, name="RBI_BACKUP_HMAC_KEY"):
    """Read the provider-injected backup key without accepting an operator file."""
    env = os.environ if env is None else env
    try:
        if env.get("RBI_ENVIRONMENT") in {"staging", "production"}:
            require_contract(env)
        return required_value(env, name, minimum_length=16).value.encode("utf-8")
    except (ManagedSecretError, UnicodeEncodeError) as exc:
        raise BackupError("managed backup authentication key is unavailable") from exc


def _decode_snapshot(path):
    try:
        return json.loads(_safe_file(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise BackupError("backup snapshot is invalid") from exc


def _workflow_summary(row):
    try:
        data = json.loads(row["payload"])
    except (TypeError, ValueError, UnicodeError) as exc:
        raise BackupError("assessment payload is invalid") from exc
    if not isinstance(data, dict):
        raise BackupError("assessment payload is invalid")
    exports = data.get("exports") or []
    jira = data.get("jira") or {}
    if not isinstance(exports, list) or any(not isinstance(exported, dict) for exported in exports) or not isinstance(jira, dict) or any(not isinstance(attempt, dict) for attempt in jira.values()):
        raise BackupError("assessment payload is invalid")
    workspace_key = row.get("workspace_key") if isinstance(row, dict) else row["workspace_key"]
    return {
        "assessment": row["assessment"],
        "revision": row["revision"],
        "workspace_key": workspace_key,
        "source_id": data.get("source_id"),
        "source_version": data.get("source_version"),
        "source_digest": data.get("source_digest"),
        "compliance_approved": bool(data.get("compliance")),
        "product_approved": bool(data.get("product_approval")),
        "export_types": sorted(exported.get("type", "") for exported in exports),
        "jira_statuses": sorted(attempt.get("status", "") for attempt in jira.values()),
    }


def _manifest(snapshot, snapshot_bytes, created_at):
    if not isinstance(snapshot, dict) or snapshot.get("schema_version") != CURRENT_SCHEMA_VERSION:
        raise BackupError("backup schema version is unsupported")
    tables = snapshot.get("tables")
    if not isinstance(tables, dict):
        raise BackupError("backup tables are invalid")
    if any(not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows) for rows in tables.values()):
        raise BackupError("backup table rows are invalid")
    identity = tables.get("workspace_identity", [])
    if len(identity) != 1 or not isinstance(identity[0].get("key"), str):
        raise BackupError("backup workspace identity is invalid")
    workspace_key = identity[0]["key"]
    for table in ("source", "assessment_revision", "catalog_revision", "pilot_observation", "artifact", "retention_run", "retention_event", "recovery_drill", "workspace_membership", "membership_audit", "durable_job", "durable_job_audit", "durable_job_retry", "processing_alert", "jira_integration_revision", "jira_integration_audit", "jira_mapping_revision", "jira_preview_snapshot", "jira_creation_intent", "jira_dispatch_attempt", "jira_dispatch_outcome", "jira_dispatch_audit", "jira_reconciliation_evidence", "jira_reconciliation_decision", "scenario_manifest", "scenario_run", "security_acceptance_manifest", "security_acceptance_result", "recovery_performance_acceptance", "pilot_release_decision", "pilot_release_attestation", "pilot_release_exception"):
        for row in tables.get(table, []):
            if row.get("workspace_key") != workspace_key:
                raise BackupError("backup workspace ownership is invalid")
    sources = []
    for row in tables.get("source", []):
        raw = _decode_snapshot_bytes(row.get("raw"))
        if not isinstance(row.get("workspace_key"), str) or row.get("workspace_key") != workspace_key or not isinstance(row.get("digest"), str) or hashlib.sha256(raw).hexdigest() != row["digest"]:
            raise BackupError("backup source digest is invalid")
        sources.append({"id": row.get("id"), "version": row.get("version"), "digest": row.get("digest"),
                        "parse_result_id": row.get("parse_result_id"),
                        "parse_result_digest": row.get("parse_result_digest")})
    artifacts = []
    for row in tables.get("artifact", []):
        artifacts.append({key: row.get(key) for key in (
            "id", "workspace_key", "artifact_type", "storage_key", "object_version", "digest", "size",
            "media_type", "provenance", "source_id", "assessment", "revision", "entity", "created_at",
        )})
    assessments = [_workflow_summary(row) for row in tables.get("assessment_revision", [])]
    table_counts = {name: len(rows) for name, rows in tables.items() if isinstance(rows, list)}
    snapshot_digest = hashlib.sha256(snapshot_bytes).hexdigest()
    backup_id = f"backup-{snapshot_digest[:16]}"
    return {
        "format": FORMAT,
        "schema_version": CURRENT_SCHEMA_VERSION,
        "backup_id": backup_id,
        "created_at": _iso(created_at),
        "workspace_key": workspace_key,
        "snapshot_sha256": snapshot_digest,
        "snapshot_size": len(snapshot_bytes),
        "table_counts": table_counts,
        "table_hashes": _table_hashes(tables),
        "sources": sorted(sources, key=lambda row: (row["id"] is None, row["id"])),
        "artifacts": sorted(artifacts, key=lambda row: (row["id"] is None, row["id"])),
        "assessments": sorted(assessments, key=lambda row: (row["assessment"], row["revision"])),
    }


def _validate_bundle(path, hmac_key):
    directory = _safe_directory(path)
    snapshot_path = _safe_file(directory / "workspace.json")
    manifest_path = _safe_file(directory / "manifest.json")
    signature_path = _safe_file(directory / "manifest.sig")
    snapshot_bytes = snapshot_path.read_bytes()
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise BackupError("backup manifest is invalid") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise BackupError("backup manifest format is unsupported")
    try:
        signature = signature_path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError) as exc:
        raise BackupError("backup manifest signature is invalid") from exc
    if not hmac.compare_digest(signature, _signature(manifest, hmac_key)):
        raise BackupError("backup manifest authentication failed")
    if manifest.get("snapshot_sha256") != hashlib.sha256(snapshot_bytes).hexdigest() or manifest.get("snapshot_size") != len(snapshot_bytes):
        raise BackupError("backup integrity manifest does not match snapshot")
    snapshot = _decode_snapshot(snapshot_path)
    try:
        created_at = datetime.fromisoformat(manifest["created_at"].replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError) as exc:
        raise BackupError("backup manifest timestamp is invalid") from exc
    expected = _manifest(snapshot, snapshot_bytes, created_at)
    for key in ("format", "schema_version", "backup_id", "workspace_key", "snapshot_sha256", "snapshot_size", "table_counts", "table_hashes", "sources", "artifacts", "assessments"):
        if manifest.get(key) != expected.get(key):
            raise BackupError("backup integrity manifest is inconsistent")
    return directory, snapshot_path, snapshot, manifest


def create_backup(source_path, destination, hmac_key, workspace_key=None):
    source_path = Path(source_path)
    if not source_path.is_absolute() or source_path.is_symlink() or not source_path.is_file():
        raise BackupError("source workspace database is unavailable")
    destination = Path(destination)
    if not destination.is_absolute() or destination.exists() or destination.parent.is_symlink():
        raise BackupError("backup destination must be a new absolute directory")
    try:
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        destination.parent.chmod(0o700)
        staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.backup-", dir=destination.parent))
        staging.chmod(0o700)
    except OSError as exc:
        raise BackupError("backup destination is unavailable") from exc
    snapshot_path = staging / "workspace.json"
    try:
        export_sqlite(source_path, snapshot_path, workspace_key=workspace_key)
        snapshot_bytes = snapshot_path.read_bytes()
        manifest = _manifest(json.loads(snapshot_bytes.decode("utf-8")), snapshot_bytes, _utc_now())
        _write_private(staging / "manifest.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8"))
        _write_private(staging / "manifest.sig", _signature(manifest, hmac_key).encode("ascii"))
        if destination.exists() or destination.is_symlink():
            raise BackupError("backup destination became occupied")
        os.replace(staging, destination)
        staging = None
    except BackupError:
        raise
    except (OSError, ValueError, UnicodeError) as exc:
        raise BackupError("backup creation failed") from exc
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
    return {"backup_id": manifest["backup_id"], "workspace_key": manifest["workspace_key"], "path": str(destination), "table_counts": manifest["table_counts"]}


def _record_drill(store, backup_id, operator_action, started, status, integrity, rpo_seconds=None, rto_seconds=None, failure_code=None):
    with closing(store.connect()) as db, db:
        db.execute(
            """INSERT INTO recovery_drill
               (workspace_key, backup_id, operator_action, started_at, completed_at, status, rpo_seconds, rto_seconds, integrity, failure_code)
               VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, ?, ?, ?, ?, ?)""",
            (store.workspace_key, backup_id, operator_action, started.strftime("%Y-%m-%dT%H:%M:%SZ"), status, rpo_seconds, rto_seconds, int(bool(integrity)), failure_code),
        )


def _verify_restored(store, snapshot, manifest):
    with closing(store.connect()) as db:
        identity = db.execute("SELECT key FROM workspace_identity WHERE singleton = 1").fetchone()
        if not identity or identity["key"] != manifest["workspace_key"]:
            raise BackupError("restored workspace identity does not match")
        for table, expected_count in manifest["table_counts"].items():
            actual = db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            if actual != expected_count:
                raise BackupError("restored table count does not match manifest")
        restored_tables = {}
        for table in manifest["table_hashes"]:
            rows = [dict(row) for row in db.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()]
            if table == "artifact":
                for row in rows:
                    content = store.artifact_store.get(row["storage_key"], ArtifactScope(row["workspace_key"], row["artifact_type"], row["source_id"], row["assessment"], row["revision"], row["entity"]), row["object_version"])
                    row["object_bytes"] = content
            restored_tables[table] = rows
        actual_hashes = _table_hashes(restored_tables)
        if actual_hashes != manifest["table_hashes"]:
            raise BackupError("restored relational history does not match manifest")
        for expected in manifest["sources"]:
            row = db.execute("SELECT id, version, digest, parse_result_id, parse_result_digest FROM source WHERE id = ?", (expected["id"],)).fetchone()
            if (not row or tuple(row) != (expected["id"], expected["version"], expected["digest"],
                                         expected["parse_result_id"], expected["parse_result_digest"])):
                raise BackupError("restored source version does not match manifest")
        rows = db.execute("SELECT * FROM assessment_revision ORDER BY assessment, revision").fetchall()
        actual_assessments = [_workflow_summary(row) for row in rows]
        if actual_assessments != manifest["assessments"]:
            raise BackupError("restored assessment history does not match manifest")
        source_versions = {row["id"]: (row["version"], row["digest"]) for row in db.execute("SELECT id, version, digest FROM source")}
        for assessment in actual_assessments:
            source_id = assessment["source_id"]
            if source_id is not None and source_id not in source_versions:
                raise BackupError("restored assessment source pin is missing")
            if source_id is not None and source_versions[source_id] != (assessment["source_version"], assessment["source_digest"]):
                raise BackupError("restored assessment source pin is invalid")
        artifact_rows = db.execute("SELECT * FROM artifact ORDER BY id").fetchall()
        actual_artifacts = []
        for row in artifact_rows:
            record = record_from_row(row)
            scope = record.scope
            content = read_artifact(store.artifact_store, record, scope)
            actual_artifacts.append({key: row[key] for key in (
                "id", "workspace_key", "artifact_type", "storage_key", "object_version", "digest", "size",
                "media_type", "provenance", "source_id", "assessment", "revision", "entity", "created_at",
            )})
            if len(content) != row["size"] or hashlib.sha256(content).hexdigest() != row["digest"]:
                raise BackupError("restored artifact integrity does not match")
        if actual_artifacts != manifest["artifacts"]:
            raise BackupError("restored artifact metadata does not match manifest")


def restore_backup(backup_path, target_path, operator_action, hmac_key, now=None):
    if operator_action not in SAFE_ACTIONS:
        raise BackupError("operator action is invalid")
    started = now or _utc_now()
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    else:
        started = started.astimezone(timezone.utc)
    directory, snapshot_path, snapshot, manifest = _validate_bundle(backup_path, hmac_key)
    target_path = Path(target_path)
    final_artifacts = target_path.with_name("artifacts")
    if (not target_path.is_absolute() or target_path.is_symlink() or target_path.exists()
            or target_path.parent.is_symlink() or final_artifacts.is_symlink() or final_artifacts.exists()):
        raise BackupError("restore target must be a new absolute database path")
    target_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target_path.parent.chmod(0o700)
    started_monotonic = monotonic()
    quarantine = Path(tempfile.mkdtemp(prefix=f".{target_path.name}.restore-", dir=target_path.parent))
    quarantine.chmod(0o700)
    temp_db = quarantine / "workspace.sqlite3"
    temp_artifacts = quarantine / "artifacts"
    store = None
    try:
        from .artifacts import LocalArtifactStore
        store = Store(temp_db, artifact_store=LocalArtifactStore(temp_artifacts))
        import_snapshot(snapshot_path, store.connect, "sqlite", store.artifact_store)
        store.workspace_key = manifest["workspace_key"]
        _verify_restored(store, snapshot, manifest)
        completed = _utc_now()
        rpo = max(0, int((started - datetime.fromisoformat(manifest["created_at"].replace("Z", "+00:00"))).total_seconds()))
        rto = max(0, int(monotonic() - started_monotonic))
        _record_drill(store, manifest["backup_id"], operator_action, started, "succeeded", True, rpo, rto)
        if target_path.exists() or final_artifacts.exists():
            raise BackupError("restore target became occupied")
        os.replace(temp_artifacts, final_artifacts)
        try:
            os.replace(temp_db, target_path)
        except Exception:
            if final_artifacts.exists() and not target_path.exists():
                os.replace(final_artifacts, temp_artifacts)
            raise
        shutil.rmtree(quarantine, ignore_errors=True)
        return {"backup_id": manifest["backup_id"], "workspace_key": manifest["workspace_key"], "status": "succeeded", "integrity": True, "rpo_seconds": rpo, "rto_seconds": rto, "target": str(target_path)}
    except BackupError as exc:
        if store is not None:
            try:
                _record_drill(store, manifest["backup_id"], operator_action, started, "failed", False, failure_code="RESTORE_VERIFY_FAILED")
            except Exception:
                pass
        shutil.rmtree(quarantine, ignore_errors=True)
        raise
    except Exception as exc:
        if store is not None:
            try:
                _record_drill(store, manifest["backup_id"], operator_action, started, "failed", False, failure_code="RESTORE_FAILED")
            except Exception:
                pass
        shutil.rmtree(quarantine, ignore_errors=True)
        raise BackupError("restore failed safely") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create or verify a workspace backup.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create")
    create.add_argument("--sqlite", required=True, type=Path)
    create.add_argument("--output", required=True, type=Path)
    create.add_argument("--workspace-key")
    restore = subparsers.add_parser("restore")
    restore.add_argument("--backup", required=True, type=Path)
    restore.add_argument("--sqlite", required=True, type=Path)
    restore.add_argument("--operator-action", required=True, choices=sorted(SAFE_ACTIONS))
    create.add_argument("--hmac-key-env", default="RBI_BACKUP_HMAC_KEY")
    restore.add_argument("--hmac-key-env", default="RBI_BACKUP_HMAC_KEY")
    args = parser.parse_args(argv)
    try:
        key = managed_hmac_key(name=args.hmac_key_env)
        result = create_backup(args.sqlite, args.output, key, args.workspace_key) if args.command == "create" else restore_backup(args.backup, args.sqlite, args.operator_action, key)
    except (BackupError, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
