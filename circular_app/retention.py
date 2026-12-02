"""Workspace-scoped retention evaluation and idempotent artifact purge."""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import argparse
import json
import os

from .artifacts import ArtifactError, ArtifactScope, artifact_key
from .sources import Store


MAX_RETENTION_DAYS = 9999
KNOWN_ARTIFACT_TYPES = frozenset({
    "source-original", "source-parsed", "assessment-evidence", "export", "draft", "index",
})


class RetentionError(ValueError):
    """A retention policy or purge operation is unsafe to execute."""


@dataclass(frozen=True)
class RetentionPolicy:
    default_days: int
    artifact_days: dict[str, int]

    def __post_init__(self):
        _validate_days(self.default_days, "default_days")
        if not isinstance(self.artifact_days, dict):
            raise RetentionError("artifact_days must be an object")
        for artifact_type, days in self.artifact_days.items():
            if artifact_type not in KNOWN_ARTIFACT_TYPES:
                raise RetentionError("artifact type is invalid")
            _validate_days(days, f"artifact_days.{artifact_type}")

    @classmethod
    def from_mapping(cls, value):
        if not isinstance(value, dict) or set(value) - {"default_days", "artifact_days"}:
            raise RetentionError("retention policy must contain only supported fields")
        return cls(value.get("default_days"), value.get("artifact_days", {}))

    @classmethod
    def from_json(cls, value):
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError, UnicodeError) as exc:
            raise RetentionError("retention policy JSON is invalid") from exc
        return cls.from_mapping(decoded)

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        raw = env.get("RBI_RETENTION_POLICY_JSON", "").strip()
        if not raw:
            raise RetentionError("RBI_RETENTION_POLICY_JSON is required for purge")
        return cls.from_json(raw)

    def days_for(self, artifact_type):
        return self.artifact_days.get(artifact_type, self.default_days)

    def as_dict(self):
        return {"default_days": self.default_days, "artifact_days": dict(sorted(self.artifact_days.items()))}


def _validate_days(value, label):
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_RETENTION_DAYS:
        raise RetentionError(f"{label} must be between 1 and {MAX_RETENTION_DAYS} days")


def _as_utc(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        clean = value.replace("Z", "+00:00")
        try:
            result = datetime.fromisoformat(clean)
        except ValueError as exc:
            raise RetentionError("retention timestamp is invalid") from exc
    else:
        raise RetentionError("retention timestamp is invalid")
    return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)


def _assessment_holds(rows):
    source_holds = defaultdict(set)
    pinned_revisions = set()
    global_holds = set()
    latest_by_assessment = {}
    decoded = []
    for row in rows:
        try:
            data = json.loads(row["payload"])
        except (TypeError, ValueError, UnicodeError):
            global_holds.add("invalid_assessment_reference")
            continue
        if not isinstance(data, dict):
            global_holds.add("invalid_assessment_reference")
            continue
        if not isinstance(row["assessment"], int) or not isinstance(row["revision"], int):
            global_holds.add("invalid_assessment_reference")
            continue
        decoded.append((row, data))
        latest_by_assessment[row["assessment"]] = max(row["revision"], latest_by_assessment.get(row["assessment"], 0))
    for row, data in decoded:
        source_id = data.get("source_id")
        if not isinstance(source_id, int) or isinstance(source_id, bool) or source_id < 1:
            global_holds.add("invalid_assessment_reference")
            continue
        if row["revision"] == latest_by_assessment[row["assessment"]]:
            source_holds[source_id].add("active_work")
        if data.get("compliance") or data.get("product_approval"):
            if not isinstance(data.get("compliance"), (dict, type(None))) or not isinstance(data.get("product_approval"), (dict, type(None))):
                global_holds.add("invalid_assessment_reference")
            else:
                source_holds[source_id].add("approval_history")
        exports = data.get("exports", [])
        if not isinstance(exports, list) or any(not isinstance(exported, dict) for exported in exports):
            global_holds.add("invalid_assessment_reference")
        elif exports:
            source_holds[source_id].add("export_history")
        jira = data.get("jira", {})
        if not isinstance(jira, dict) or any(not isinstance(attempt, dict) for attempt in jira.values()):
            global_holds.add("invalid_assessment_reference")
        elif any(attempt.get("status") in {"dispatching", "uncertain"} for attempt in jira.values()):
            source_holds[source_id].add("unresolved_integration")
        pinned_revisions.add((row["assessment"], row["revision"]))
    return source_holds, pinned_revisions, global_holds


def _event(db, run_id, workspace_key, artifact, action, reason):
    db.execute(
        """INSERT INTO retention_event
           (run_id, workspace_key, artifact_id, action, reason, storage_key, digest, object_version)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (run_id, workspace_key, artifact["id"], action, reason, artifact["storage_key"], artifact["digest"], artifact["object_version"]),
    )


def _new_run(db, dialect, workspace_key, policy):
    statement = """INSERT INTO retention_run (workspace_key, policy, status)
                   VALUES (?, ?, 'running')"""
    if dialect == "postgres":
        statement += " RETURNING id"
        return db.execute(statement, (workspace_key, json.dumps(policy.as_dict(), sort_keys=True))).fetchone()[0]
    cursor = db.execute(statement, (workspace_key, json.dumps(policy.as_dict(), sort_keys=True)))
    return cursor.lastrowid


def purge_workspace(store, policy, now=None, dry_run=False):
    """Evaluate and purge one workspace, returning a content-free summary."""
    if not isinstance(policy, RetentionPolicy):
        policy = RetentionPolicy.from_mapping(policy)
    now = _as_utc(now or datetime.now(timezone.utc))
    workspace_key = store.workspace_key
    summary = {"evaluated": 0, "purged": 0, "alerts_purged": 0, "protected": 0, "deferred": 0, "retained": 0, "reasons": Counter()}
    run_id = None
    try:
        with closing(store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            run_id = _new_run(db, getattr(store, "dialect", "sqlite"), workspace_key, policy)
            db.commit()
            artifacts = db.execute(
                "SELECT * FROM artifact WHERE workspace_key = ? ORDER BY id", (workspace_key,)
            ).fetchall()
            assessments = db.execute(
                "SELECT assessment, revision, payload FROM assessment_revision WHERE workspace_key = ? OR workspace_key IS NULL",
                (workspace_key,),
            ).fetchall()
            source_holds, pinned_revisions, global_holds = _assessment_holds(assessments)
            summary["evaluated"] = len(artifacts)
            for artifact in artifacts:
                reasons = set(global_holds) | set(source_holds.get(artifact["source_id"], set()))
                if artifact["assessment"] is not None and (artifact["assessment"], artifact["revision"]) in pinned_revisions:
                    reasons.add("pinned_revision")
                if reasons:
                    reason = ";".join(sorted(reasons))
                    db.execute("BEGIN IMMEDIATE")
                    _event(db, run_id, workspace_key, artifact, "protected", reason)
                    db.commit()
                    summary["protected"] += 1
                    summary["reasons"][reason] += 1
                    continue
                try:
                    cutoff = now - timedelta(days=policy.days_for(artifact["artifact_type"]))
                    expired = _as_utc(artifact["created_at"]) < cutoff
                except RetentionError:
                    reason = "invalid_created_at"
                    db.execute("BEGIN IMMEDIATE")
                    _event(db, run_id, workspace_key, artifact, "deferred", reason)
                    db.commit()
                    summary["deferred"] += 1
                    summary["reasons"][reason] += 1
                    continue
                if not expired:
                    db.execute("BEGIN IMMEDIATE")
                    _event(db, run_id, workspace_key, artifact, "retained", "within_retention")
                    db.commit()
                    summary["retained"] += 1
                    summary["reasons"]["within_retention"] += 1
                    continue
                if dry_run:
                    reason = "dry_run"
                    db.execute("BEGIN IMMEDIATE")
                    _event(db, run_id, workspace_key, artifact, "deferred", reason)
                    db.commit()
                    summary["deferred"] += 1
                    summary["reasons"][reason] += 1
                    continue
                scope = ArtifactScope(
                    workspace_key, artifact["artifact_type"], artifact["source_id"],
                    artifact["assessment"], artifact["revision"], artifact["entity"],
                )
                try:
                    if artifact["storage_key"] != artifact_key(scope, artifact["digest"]):
                        raise RetentionError("artifact key does not match its scope and digest")
                except (ArtifactError, RetentionError, TypeError, ValueError):
                    reason = "invalid_artifact_key"
                    db.execute("BEGIN IMMEDIATE")
                    _event(db, run_id, workspace_key, artifact, "deferred", reason)
                    db.commit()
                    summary["deferred"] += 1
                    summary["reasons"][reason] += 1
                    continue
                db.execute("BEGIN IMMEDIATE")
                _event(db, run_id, workspace_key, artifact, "deletion_started", "expired_unreferenced")
                db.commit()
                try:
                    store.artifact_store.delete(artifact["storage_key"], scope, artifact["object_version"])
                except (ArtifactError, OSError, ValueError, TypeError):
                    reason = "object_delete_unavailable"
                    db.execute("BEGIN IMMEDIATE")
                    _event(db, run_id, workspace_key, artifact, "deferred", reason)
                    db.commit()
                    summary["deferred"] += 1
                    summary["reasons"][reason] += 1
                    continue
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM artifact WHERE id = ?", (artifact["id"],))
                _event(db, run_id, workspace_key, artifact, "purged", "expired_unreferenced")
                db.commit()
                summary["purged"] += 1
                summary["reasons"]["expired_unreferenced"] += 1
            if not dry_run:
                alert_cutoff = now - timedelta(days=policy.default_days)
                db.execute("BEGIN IMMEDIATE")
                deleted = db.execute(
                    "DELETE FROM processing_alert WHERE workspace_key = ? AND last_seen_at < ?",
                    (workspace_key, alert_cutoff.isoformat().replace("+00:00", "Z")),
                )
                summary["alerts_purged"] = deleted.rowcount
                db.commit()
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """UPDATE retention_run
                   SET completed_at = CURRENT_TIMESTAMP, status = 'completed',
                       evaluated = ?, purged = ?, protected = ?, deferred = ?, retained = ?
                   WHERE id = ?""",
                (summary["evaluated"], summary["purged"], summary["protected"], summary["deferred"], summary["retained"], run_id),
            )
            db.commit()
    except Exception as exc:
        if run_id is not None:
            try:
                with closing(store.connect()) as failed_db, failed_db:
                    failed_db.execute("BEGIN IMMEDIATE")
                    failed_db.execute(
                        """UPDATE retention_run
                           SET completed_at = CURRENT_TIMESTAMP, status = 'failed',
                               evaluated = ?, purged = ?, protected = ?, deferred = ?, retained = ?
                           WHERE id = ?""",
                        (summary["evaluated"], summary["purged"], summary["protected"], summary["deferred"], summary["retained"], run_id),
                    )
            except Exception:
                pass
        raise RetentionError("retention run failed safely") from exc
    summary["run_id"] = run_id
    summary["reasons"] = dict(summary["reasons"])
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate and purge protected workspace artifacts.")
    database = parser.add_mutually_exclusive_group(required=True)
    database.add_argument("--sqlite", help="absolute SQLite workspace database path")
    database.add_argument("--database-url", help="managed PostgreSQL URL")
    parser.add_argument("--policy-json", help="retention policy JSON; defaults to RBI_RETENTION_POLICY_JSON")
    parser.add_argument("--dry-run", action="store_true", help="record deferred decisions without deleting")
    parser.add_argument("--confirm-purge", action="store_true", help="required acknowledgement for destructive deletion")
    args = parser.parse_args(argv)
    if not args.dry_run and not args.confirm_purge:
        parser.error("--confirm-purge is required unless --dry-run is used")
    try:
        policy = RetentionPolicy.from_json(args.policy_json) if args.policy_json else RetentionPolicy.from_env()
        if args.database_url:
            from .artifacts import S3ArtifactStore
            from .database import PostgresStore
            bucket = os.environ.get("RBI_ARTIFACT_BUCKET", "").strip()
            kms_key_id = os.environ.get("RBI_ARTIFACT_KMS_KEY_ID", "").strip()
            if not bucket or not kms_key_id:
                raise RetentionError("managed purge requires RBI_ARTIFACT_BUCKET and RBI_ARTIFACT_KMS_KEY_ID")
            store = PostgresStore(args.database_url, artifact_store=S3ArtifactStore(bucket, kms_key_id))
        else:
            store = Store(args.sqlite)
        result = purge_workspace(store, policy, dry_run=args.dry_run)
    except (RetentionError, OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
