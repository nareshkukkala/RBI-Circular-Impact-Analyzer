"""Managed PostgreSQL adapter with a small compatibility boundary for owner modules."""

from contextlib import closing
from hashlib import sha256
import re

from .migrations import apply_migrations, schema_ready
from .sources import Store


def _translate_sql(statement):
    statement = statement.replace("BEGIN IMMEDIATE", "BEGIN")
    statement = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", statement, flags=re.IGNORECASE)
    statement = statement.replace("datetime('now', ?)", "CURRENT_TIMESTAMP + %s::interval")
    statement = statement.replace("json_array_length(json_extract(r.payload, '$.obligations'))", "jsonb_array_length((r.payload::jsonb -> 'obligations'))")
    statement = re.sub(
        r"json_extract\((\w+)\.payload, '\$\.source_id'\)",
        r"(\1.payload::jsonb ->> 'source_id')::integer",
        statement,
    )
    statement = re.sub(
        r"json_extract\((\w+)\.payload, '\$\.(\w+)'\)",
        r"(\1.payload::jsonb ->> '\2')",
        statement,
    )
    statement = statement.replace(
        "(julianday(MIN(r.created)) - julianday(c.created)) * 86400",
        "EXTRACT(EPOCH FROM (MIN(r.created) - c.created))",
    )
    statement = statement.replace(
        "SELECT name FROM sqlite_master WHERE type='table'",
        "SELECT table_name AS name FROM information_schema.tables WHERE table_schema='public'",
    )
    return statement.replace("?", "%s")


class PostgresRow(dict):
    """Mapping row that retains the SQLite row's integer-index behavior."""

    def __init__(self, columns, values):
        super().__init__(zip(columns, values))
        self._values = tuple(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class PostgresCursor:
    def __init__(self, cursor):
        self.cursor = cursor
        self.columns = tuple(column.name if hasattr(column, "name") else column[0] for column in (cursor.description or ()))

    @property
    def lastrowid(self):
        return getattr(self.cursor, "lastrowid", None)

    @property
    def rowcount(self):
        return self.cursor.rowcount

    def _row(self, row):
        return PostgresRow(self.columns, row) if row is not None and not isinstance(row, dict) else row

    def fetchone(self):
        return self._row(self.cursor.fetchone())

    def fetchall(self):
        return [self._row(row) for row in self.cursor.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class PostgresConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, statement, params=()):
        ignore = bool(re.search(r"INSERT\s+OR\s+IGNORE\s+INTO", statement, re.IGNORECASE))
        translated = _translate_sql(statement)
        if ignore:
            translated = translated.rstrip().rstrip(";")
            returning = re.search(r"\s+RETURNING\s+.+\Z", translated, re.IGNORECASE | re.DOTALL)
            if returning:
                translated = (
                    translated[:returning.start()].rstrip()
                    + " ON CONFLICT DO NOTHING"
                    + translated[returning.start():]
                )
            else:
                translated += " ON CONFLICT DO NOTHING"
        cursor = self.connection.cursor()
        cursor.execute(translated, tuple(params))
        if statement.strip().upper() == "BEGIN IMMEDIATE":
            cursor.execute("SELECT pg_advisory_xact_lock(48172601)")
        return PostgresCursor(cursor)

    def executescript(self, script):
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)

    def commit(self):
        return self.connection.commit()

    def rollback(self):
        return self.connection.rollback()

    def close(self):
        return self.connection.close()

    def __enter__(self):
        self.connection.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self.connection.__exit__(exc_type, exc_value, traceback)


class PostgresStore(Store):
    """Store implementation for a PostgreSQL URL supplied by managed secrets."""

    def __init__(self, url, connector=None, artifact_store=None):
        self.path = url
        self.dialect = "postgres"
        self._connector = connector
        self.artifact_store = artifact_store
        apply_migrations(self.connect, self.dialect)
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO workspace_identity VALUES (1, ?)", (sha256(url.encode()).hexdigest()[:32],))
            self.workspace_key = db.execute("SELECT key FROM workspace_identity WHERE singleton=1").fetchone()[0]
            for table in ("source", "catalog_revision", "pilot_observation", "assessment_revision"):
                db.execute(f"UPDATE {table} SET workspace_key = ? WHERE workspace_key IS NULL", (self.workspace_key,))
        self._backfill_artifacts()

    def connect(self):
        if self._connector is None:
            try:
                import psycopg
            except ImportError as exc:
                raise RuntimeError("PostgreSQL driver is unavailable") from exc
            raw = psycopg.connect(self.path)
        else:
            raw = self._connector(self.path)
        return PostgresConnection(raw)

    def schema_ready(self):
        return schema_ready(self.connect, self.dialect)
