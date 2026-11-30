"""Production WSGI boundary for supported WSGI servers."""

from .access import configured_accounts
from .config import ConfigurationError, RuntimeConfig
from .__main__ import application
from .sources import Store
from .telemetry import configure_logging


def create_app(env=None, store_factory=Store, application_factory=application):
    """Build the production application, failing before serving on bad config."""
    config = RuntimeConfig.from_env(env)
    try:
        accounts = configured_accounts(config.accounts_file)
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        raise ConfigurationError("RBI_ACCOUNTS_FILE does not contain valid named accounts.") from exc
    try:
        store = store_factory(config.database_path)
    except Exception as exc:
        raise ConfigurationError("RBI_DATA_DIR could not initialize the workspace database.") from exc
    return application_factory(
        store,
        password=None,
        named_accounts=accounts,
        audit_retention=config.retention_days,
        logger=configure_logging(),
    )


app = create_app()
