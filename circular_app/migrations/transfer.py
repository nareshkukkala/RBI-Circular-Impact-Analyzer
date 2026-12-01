"""Safe, content-preserving export/import between SQLite and relational stores."""

import base64
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile

from . import CURRENT_SCHEMA_VERSION, REQUIRED_TABLES, MigrationError, apply_migrations, schema_ready


TRANSFER_TABLES = (
    "source", "supplied_source_link", "workspace_identity", "assessment_revision",
    "catalog_revision", "pilot_observation",
)
TRANSFER_COLUMNS = {
    "source": ("id", "publisher", "source_url", "final_url", "version", "content_type", "digest", "raw", "title", "reference", "publication_date", "body_text", "parse_status", "imported_at"),
    "supplied_source_link": ("source_id", "url"),
    "workspace_identity": ("singleton", "key"),
    "assessment_revision": ("assessment", "revision", "payload", "actor", "event", "created"),
    "catalog_revision": ("kind", "id", "version", "payload", "original", "actor", "created"),
    "pilot_observation": ("id", "benchmark", "segment", "issuer", "quality", "track", "metric", "blocker", "numerator", "denominator", "manual_seconds", "assisted_seconds", "source_pages", "baseline_pages", "actor", "recorded_at"),
}
PRIMARY_KEYS = {
    "source": ("id",),
    "supplied_source_link": ("source_id", "url"),
    "workspace_identity": ("singleton",),
    "assessment_revision": ("assessment", "revision"),
    "catalog_revision": ("kind", "id", "version"),
    "pilot_observation": ("id",),
}


def _encode(value):
    if isinstance(value, bytes):
        return {"__bytes__": base64.b64encode(value).decode("ascii")}
    return value


def _decode(value):
    if isinstance(value, dict) and set(value) == {"__bytes__"}:
        try:
            return base64.b64decode(value["__bytes__"], validate=True)
        except (ValueError, TypeError):
            raise MigrationError("transfer payload contains invalid binary data")
    return value


def export_sqlite(source_path, output_path):
    """Write an external mode-0600 JSON snapshot without changing the source DB."""
    source_path = Path(source_path)
    output_path = Path(output_path)
    if not source_path.is_absolute() or not source_path.is_file() or source_path.is_symlink():
        raise MigrationError("SQLite source database is unavailable")
    if not output_path.is_absolute() or output_path.resolve() == source_path.resolve():
        raise MigrationError("transfer snapshot must be a separate absolute path")
    if stat.S_IMODE(source_path.stat().st_mode) & 0o077:
        raise MigrationError("SQLite source database permissions are unsafe")
    if not schema_ready(lambda: sqlite3.connect(source_path), "sqlite"):
        raise MigrationError("SQLite source schema is not ready")
    with closing(sqlite3.connect(source_path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        tables = {}
        for table in TRANSFER_TABLES:
            rows = db.execute(f'SELECT * FROM "{table}"').fetchall()
            tables[table] = [{key: _encode(row[key]) for key in row.keys()} for row in rows]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"schema_version": CURRENT_SCHEMA_VERSION, "tables": tables}, ensure_ascii=False).encode("utf-8")
    temp_path = None
    try:
        fd, temp_name = tempfile.mkstemp(prefix=".transfer-", dir=output_path.parent)
        temp_path = Path(temp_name)
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "wb") as target:
            target.write(payload)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temp_path, output_path)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    return output_path


def import_snapshot(snapshot_path, connect, dialect="sqlite"):
    """Import a validated snapshot into an already-migrated target transactionally."""
    snapshot_path = Path(snapshot_path)
    if not snapshot_path.is_absolute() or not snapshot_path.is_file() or snapshot_path.is_symlink() or stat.S_IMODE(snapshot_path.stat().st_mode) & 0o077:
        raise MigrationError("transfer snapshot permissions are unsafe")
    try:
        snapshot = json.loads(Path(snapshot_path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise MigrationError("transfer snapshot is invalid") from exc
    if not isinstance(snapshot, dict) or snapshot.get("schema_version") != CURRENT_SCHEMA_VERSION:
        raise MigrationError("transfer schema version is unsupported")
    tables = snapshot.get("tables")
    if not isinstance(tables, dict) or set(tables) != set(TRANSFER_TABLES):
        raise MigrationError("transfer tables are incomplete")
    if not schema_ready(connect, dialect):
        raise MigrationError("target schema is not ready")
    connection = connect()
    try:
        for table in TRANSFER_TABLES:
            rows = tables[table]
            if not isinstance(rows, list):
                raise MigrationError("transfer table rows are invalid")
            for row in rows:
                if not isinstance(row, dict) or tuple(row) != TRANSFER_COLUMNS[table]:
                    raise MigrationError("transfer row is invalid")
                columns = tuple(row)
                if any(not isinstance(column, str) or not column.replace("_", "").isalnum() for column in columns):
                    raise MigrationError("transfer column is invalid")
                decoded = {column: _decode(row[column]) for column in columns}
                if table in {"assessment_revision", "catalog_revision"}:
                    try:
                        json.loads(decoded["payload"])
                    except (TypeError, ValueError, UnicodeError) as exc:
                        raise MigrationError("transfer JSON payload is invalid") from exc
                if table == "source" and (not isinstance(decoded["raw"], bytes) or not isinstance(decoded["digest"], str) or len(decoded["digest"]) != 64):
                    raise MigrationError("transfer source evidence is invalid")
                placeholders = ", ".join("?" for _ in columns)
                quoted = ", ".join(f'"{column}"' for column in columns)
                statement = f'INSERT OR IGNORE INTO "{table}" ({quoted}) VALUES ({placeholders})'
                cursor = connection.execute(statement, tuple(decoded[column] for column in columns))
                if cursor.rowcount == 0:
                    key_columns = PRIMARY_KEYS[table]
                    key_where = " AND ".join(f'"{column}" = ?' for column in key_columns)
                    existing = connection.execute(
                        f'SELECT {quoted} FROM "{table}" WHERE {key_where}',
                        tuple(decoded[column] for column in key_columns),
                    ).fetchone()
                    if not existing or any(existing[column] != decoded[column] for column in columns):
                        raise MigrationError("transfer conflicts with existing data")
        if dialect == "postgres":
            for table in ("source", "pilot_observation"):
                connection.execute(
                    "SELECT setval(pg_get_serial_sequence(?, 'id'), COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM " + table,
                    (table,),
                )
        commit = getattr(connection, "commit", None)
        if commit:
            commit()
    except Exception as exc:
        rollback = getattr(connection, "rollback", None)
        if rollback:
            rollback()
        if isinstance(exc, MigrationError):
            raise
        raise MigrationError("transfer import failed") from exc
    finally:
        close = getattr(connection, "close", None)
        if close:
            close()
