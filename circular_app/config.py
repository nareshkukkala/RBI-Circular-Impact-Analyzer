"""Strict configuration for the deployable production runtime."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit


class ConfigurationError(ValueError):
    """Raised when production configuration cannot be used safely."""


RETENTION_PATTERN = re.compile(r"[1-9][0-9]{0,3}\Z")


@dataclass(frozen=True)
class RuntimeConfig:
    data_dir: Path
    accounts_file: Path
    retention_days: int | None = None
    database_url: str | None = None
    artifact_bucket: str | None = None
    artifact_kms_key_id: str | None = None

    @property
    def database_path(self):
        return self.data_dir / "workspace.sqlite3"

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        data_dir = cls._directory(env.get("RBI_DATA_DIR"), "RBI_DATA_DIR")
        accounts_file = cls._file(env.get("RBI_ACCOUNTS_FILE"), "RBI_ACCOUNTS_FILE")
        raw_retention = env.get("RBI_AUDIT_RETENTION_DAYS", "")
        if raw_retention and not RETENTION_PATTERN.fullmatch(raw_retention):
            raise ConfigurationError(
                "RBI_AUDIT_RETENTION_DAYS must be a positive day count up to 9999."
            )
        database_url = env.get("RBI_DATABASE_URL", "").strip()
        if database_url:
            try:
                parsed = urlsplit(database_url)
            except ValueError as exc:
                raise ConfigurationError("RBI_DATABASE_URL must be a PostgreSQL URL.") from exc
            if parsed.scheme not in {"postgres", "postgresql"} or not parsed.hostname or any(char.isspace() for char in database_url):
                raise ConfigurationError("RBI_DATABASE_URL must be a PostgreSQL URL.")
        artifact_bucket = env.get("RBI_ARTIFACT_BUCKET", "").strip() or None
        artifact_kms_key_id = env.get("RBI_ARTIFACT_KMS_KEY_ID", "").strip() or None
        if artifact_bucket and not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{1,61}[a-z0-9])?", artifact_bucket):
            raise ConfigurationError("RBI_ARTIFACT_BUCKET must be a valid object-storage bucket name.")
        if bool(artifact_bucket) != bool(artifact_kms_key_id):
            raise ConfigurationError("RBI_ARTIFACT_BUCKET and RBI_ARTIFACT_KMS_KEY_ID must be configured together.")
        if artifact_kms_key_id and not re.fullmatch(r"arn:aws:kms:[a-z0-9-]+:[0-9]{12}:key/[A-Za-z0-9-]+", artifact_kms_key_id):
            raise ConfigurationError("RBI_ARTIFACT_KMS_KEY_ID must be a customer-managed KMS key ARN.")
        return cls(data_dir, accounts_file, int(raw_retention) if raw_retention else None, database_url or None, artifact_bucket, artifact_kms_key_id)

    @staticmethod
    def _directory(value, name):
        if not value:
            raise ConfigurationError(f"{name} is required for the production runtime.")
        try:
            path = Path(value)
        except TypeError as exc:
            raise ConfigurationError(f"{name} must be an existing absolute directory.") from exc
        if not path.is_absolute() or not path.exists() or not path.is_dir():
            raise ConfigurationError(f"{name} must be an existing absolute directory.")
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise ConfigurationError(f"{name} must not be accessible by group or other users.")
        return path

    @staticmethod
    def _file(value, name):
        if not value:
            raise ConfigurationError(f"{name} is required for the production runtime.")
        try:
            path = Path(value)
        except TypeError as exc:
            raise ConfigurationError(f"{name} must be an existing absolute file.") from exc
        if not path.is_absolute() or not path.exists() or not path.is_file():
            raise ConfigurationError(f"{name} must be an existing absolute file.")
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise ConfigurationError(f"{name} must not be accessible by group or other users.")
        return path
