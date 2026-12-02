"""Production WSGI boundary for supported WSGI servers."""

import os

from .access import configured_accounts
from .artifacts import LocalArtifactStore, S3ArtifactStore
from .config import ConfigurationError, RuntimeConfig
from .database import PostgresStore
from .__main__ import application
from .sources import Store
from .telemetry import configure_logging
from .identity import HostedIdentityVerifier


def create_app(env=None, store_factory=Store, application_factory=application):
    """Build the production application, failing before serving on bad config."""
    if env is None and not os.environ.get("RBI_ENVIRONMENT"):
        raise ConfigurationError("RBI_ENVIRONMENT must be explicitly configured for the WSGI runtime.")
    config = RuntimeConfig.from_env(env)
    try:
        accounts = configured_accounts(config.accounts_file)
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        raise ConfigurationError("RBI_ACCOUNTS_FILE does not contain valid named accounts.") from exc
    try:
        store_path = config.database_url or config.database_path
        if store_factory is not Store:
            store = store_factory(store_path)
        else:
            artifact_store = (
                S3ArtifactStore(config.artifact_bucket, config.artifact_kms_key_id)
                if config.artifact_bucket else LocalArtifactStore(config.data_dir / "artifacts")
            )
            store = PostgresStore(store_path, artifact_store=artifact_store) if config.database_url else Store(
                store_path, artifact_store=artifact_store
            )
    except Exception as exc:
        raise ConfigurationError("RBI_DATA_DIR could not initialize the workspace database.") from exc
    verifier = HostedIdentityVerifier(config.identity_config) if config.identity_config else None
    return application_factory(
        store,
        password=None,
        named_accounts=accounts,
        auth_mode=config.auth_mode,
        identity_verifier=verifier,
        audit_retention=config.retention_days,
        logger=configure_logging(),
    )


app = create_app()
