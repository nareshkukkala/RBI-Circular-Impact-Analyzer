"""Operator CLI for applying and validating the transactional schema."""

import argparse
import os
from pathlib import Path
import sqlite3
import sys

from . import MigrationError, schema_ready
from .transfer import export_sqlite, import_snapshot
from ..config import ConfigurationError, managed_service_values


def _sqlite_connect(path):
    return sqlite3.connect(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Apply or validate the transactional schema.")
    parser.add_argument("--sqlite", type=Path)
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--export-snapshot", type=Path)
    parser.add_argument("--import-snapshot", type=Path)
    args = parser.parse_args(argv)
    try:
        environment = os.environ.get("RBI_ENVIRONMENT", "development")
        if environment in {"staging", "production"}:
            try:
                managed_service_values(os.environ, environment)
            except ConfigurationError as exc:
                failure = MigrationError("managed database and artifact secrets are unavailable")
                failure.code = "MIGRATIONS_SECRET_CONTRACT_INVALID"
                raise failure from exc
            if args.sqlite is not None:
                raise MigrationError("managed environments cannot use SQLite")
        database_url = os.environ.get("RBI_DATABASE_URL", "")
        if database_url:
            if args.sqlite is not None or args.export_snapshot:
                raise MigrationError("choose one database target and export only from SQLite")
            from ..database import PostgresStore
            from ..artifacts import S3ArtifactStore

            bucket = os.environ.get("RBI_ARTIFACT_BUCKET", "")
            artifact_store = S3ArtifactStore(bucket, os.environ.get("RBI_ARTIFACT_KMS_KEY_ID")) if bucket else None
            store = PostgresStore(database_url, artifact_store=artifact_store)
            if args.validate_only and not store.schema_ready():
                raise MigrationError("transactional schema is not ready")
            if args.import_snapshot:
                import_snapshot(args.import_snapshot, store.connect, "postgres", store.artifact_store)
        else:
            if args.sqlite is None or not args.sqlite.is_absolute():
                raise MigrationError("an absolute --sqlite path or RBI_DATABASE_URL is required")
            if args.validate_only:
                if not args.sqlite.is_file() or not schema_ready(lambda: _sqlite_connect(args.sqlite), "sqlite"):
                    raise MigrationError("transactional schema is not ready")
            else:
                from ..sources import Store

                store = Store(args.sqlite)
                if args.export_snapshot:
                    export_sqlite(args.sqlite, args.export_snapshot)
                if args.import_snapshot:
                    import_snapshot(args.import_snapshot, store.connect, "sqlite", store.artifact_store)
        print("MIGRATIONS_OK")
        return 0
    except MigrationError as exc:
        print(f"MIGRATIONS_FAILED code={exc.code}", file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError):
        print("MIGRATIONS_FAILED code=UNAVAILABLE", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
