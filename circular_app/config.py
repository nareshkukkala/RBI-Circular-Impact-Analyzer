"""Strict configuration for the deployable production runtime."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

from .identity import IdentityConfig
from .secrets import ManagedSecretError, SecretContract


class ConfigurationError(ValueError):
    """Raised when production configuration cannot be used safely."""


RETENTION_PATTERN = re.compile(r"[1-9][0-9]{0,3}\Z")
POSTGRES_SCHEMES = {"postgres", "postgresql"}
BUCKET_PATTERN = re.compile(r"[a-z0-9](?:[a-z0-9.-]{1,61}[a-z0-9])?\Z")
KMS_KEY_PATTERN = re.compile(r"arn:aws:kms:[a-z0-9-]+:[0-9]{12}:key/[A-Za-z0-9-]+\Z")


def managed_service_values(env, environment=None):
    """Validate the shared DB/object-storage contract for managed runtimes."""
    env = os.environ if env is None else env
    environment = environment or str(env.get("RBI_ENVIRONMENT", "development")).strip().lower()
    if environment in {"staging", "production"}:
        try:
            SecretContract.from_env(env, required=True)
        except ManagedSecretError as exc:
            raise ConfigurationError("Managed secret contract is invalid.") from exc
    database_value = env.get("RBI_DATABASE_URL", "")
    if environment in {"staging", "production"} and (not isinstance(database_value, str) or not database_value.strip()):
        raise ConfigurationError("RBI_DATABASE_URL is required for managed environments.")
    database_url = database_value.strip() if isinstance(database_value, str) else ""
    if database_url:
        try:
            parsed = urlsplit(database_url)
        except ValueError as exc:
            raise ConfigurationError("RBI_DATABASE_URL must be a PostgreSQL URL.") from exc
        if parsed.scheme not in POSTGRES_SCHEMES or not parsed.hostname or any(char.isspace() for char in database_url):
            raise ConfigurationError("RBI_DATABASE_URL must be a PostgreSQL URL.")
    artifact_value = env.get("RBI_ARTIFACT_BUCKET", "")
    kms_value = env.get("RBI_ARTIFACT_KMS_KEY_ID", "")
    artifact_bucket = artifact_value.strip() if isinstance(artifact_value, str) else ""
    artifact_kms_key_id = kms_value.strip() if isinstance(kms_value, str) else ""
    if artifact_bucket and not BUCKET_PATTERN.fullmatch(artifact_bucket):
        raise ConfigurationError("RBI_ARTIFACT_BUCKET must be a valid object-storage bucket name.")
    if bool(artifact_bucket) != bool(artifact_kms_key_id):
        raise ConfigurationError("RBI_ARTIFACT_BUCKET and RBI_ARTIFACT_KMS_KEY_ID must be configured together.")
    if environment in {"staging", "production"} and not artifact_bucket:
        raise ConfigurationError("Managed environments require encrypted object storage.")
    if artifact_kms_key_id and not KMS_KEY_PATTERN.fullmatch(artifact_kms_key_id):
        raise ConfigurationError("RBI_ARTIFACT_KMS_KEY_ID must be a customer-managed KMS key ARN.")
    return database_url or None, artifact_bucket or None, artifact_kms_key_id or None


@dataclass(frozen=True)
class RuntimeConfig:
    data_dir: Path
    accounts_file: Path
    retention_days: int | None = None
    database_url: str | None = None
    artifact_bucket: str | None = None
    artifact_kms_key_id: str | None = None
    environment: str = "development"
    auth_mode: str = "local"
    identity_config: IdentityConfig | None = None
    secret_contract: SecretContract | None = None

    @property
    def database_path(self):
        return self.data_dir / "workspace.sqlite3"

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        data_dir = cls._directory(env.get("RBI_DATA_DIR"), "RBI_DATA_DIR")
        accounts_file = cls._file(env.get("RBI_ACCOUNTS_FILE"), "RBI_ACCOUNTS_FILE")
        environment_value = env.get("RBI_ENVIRONMENT", "development")
        if not isinstance(environment_value, str):
            raise ConfigurationError("RBI_ENVIRONMENT must be a string.")
        environment = environment_value.strip().lower()
        if environment not in {"development", "test", "staging", "production"}:
            raise ConfigurationError("RBI_ENVIRONMENT must be development, test, staging, or production.")
        auth_mode_value = env.get("RBI_AUTH_MODE", "")
        if not isinstance(auth_mode_value, str):
            raise ConfigurationError("RBI_AUTH_MODE must be a string.")
        auth_mode = auth_mode_value.strip().lower()
        if not auth_mode:
            auth_mode = "oidc" if environment in {"staging", "production"} else "local"
        if auth_mode not in {"local", "oidc"}:
            raise ConfigurationError("RBI_AUTH_MODE must be local or oidc.")
        if auth_mode == "local" and environment in {"staging", "production"}:
            raise ConfigurationError("Hosted identity is required in staging and production.")
        try:
            secret_contract = SecretContract.from_env(env, required=environment in {"staging", "production"})
        except ManagedSecretError as exc:
            raise ConfigurationError("Managed secret contract is invalid.") from exc
        raw_retention = env.get("RBI_AUDIT_RETENTION_DAYS", "")
        if raw_retention and not RETENTION_PATTERN.fullmatch(raw_retention):
            raise ConfigurationError(
                "RBI_AUDIT_RETENTION_DAYS must be a positive day count up to 9999."
            )
        database_url, artifact_bucket, artifact_kms_key_id = managed_service_values(env, environment)
        identity_config = None
        if auth_mode == "oidc":
            provider_value = env.get("RBI_OIDC_PROVIDER", "cognito")
            issuer_value = env.get("RBI_OIDC_ISSUER", "")
            audience_value = env.get("RBI_OIDC_AUDIENCE", "")
            jwks_value = env.get("RBI_OIDC_JWKS_URL", "")
            revocation_value = env.get("RBI_OIDC_REVOCATION_FILE", "")
            if not all(isinstance(value, str) for value in (provider_value, issuer_value, audience_value, jwks_value, revocation_value)):
                raise ConfigurationError("Hosted identity configuration values must be strings.")
            provider = provider_value.strip().lower()
            if provider != "cognito":
                raise ConfigurationError("RBI_OIDC_PROVIDER must be cognito.")
            issuer = issuer_value.strip().rstrip("/")
            audience = audience_value.strip()
            if not issuer or not audience:
                raise ConfigurationError("RBI_OIDC_ISSUER and RBI_OIDC_AUDIENCE are required for hosted identity.")
            try:
                parsed_issuer = urlsplit(issuer)
                jwks_url = jwks_value.strip() or issuer + "/.well-known/jwks.json"
                parsed_jwks = urlsplit(jwks_url)
                issuer_port = parsed_issuer.port or 443
                jwks_port = parsed_jwks.port or 443
            except ValueError as exc:
                raise ConfigurationError("Hosted identity URLs are invalid.") from exc
            issuer_origin = (parsed_issuer.scheme.lower(), parsed_issuer.hostname.lower() if parsed_issuer.hostname else None, issuer_port)
            jwks_origin = (parsed_jwks.scheme.lower(), parsed_jwks.hostname.lower() if parsed_jwks.hostname else None, jwks_port)
            if (parsed_issuer.scheme != "https" or not parsed_issuer.hostname
                    or parsed_issuer.username or parsed_issuer.password
                    or parsed_issuer.query or parsed_issuer.fragment
                    or parsed_jwks.scheme != "https" or not parsed_jwks.hostname
                    or parsed_jwks.username or parsed_jwks.password
                    or parsed_jwks.query or parsed_jwks.fragment
                    or issuer_origin != jwks_origin
                    or parsed_issuer.hostname != "cognito-idp.ap-south-1.amazonaws.com"
                    or not re.fullmatch(r"/ap-south-1_[A-Za-z0-9]+", parsed_issuer.path)):
                raise ConfigurationError("Hosted identity issuer and JWKS URLs must be HTTPS and same-origin.")
            revocation_value = revocation_value.strip()
            revocation_file = Path(revocation_value) if revocation_value else data_dir / "revoked-identities.json"
            if not revocation_file.is_absolute():
                raise ConfigurationError("RBI_OIDC_REVOCATION_FILE must be an absolute path.")
            identity_config = IdentityConfig(provider, issuer, audience, jwks_url, revocation_file)
        return cls(
            data_dir, accounts_file, int(raw_retention) if raw_retention else None,
            database_url or None, artifact_bucket, artifact_kms_key_id,
            environment, auth_mode, identity_config,
            secret_contract,
        )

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
