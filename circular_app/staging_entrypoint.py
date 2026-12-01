"""Prepare staging-only secret material before starting the production process."""

import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile

from .access import configured_accounts


def _fail(code):
    raise SystemExit(f"STAGING_STARTUP_FAILED code={code}")


def prepare_environment(env=None):
    """Materialize only the staging account file, then return its path."""
    env = os.environ if env is None else env
    raw_accounts = env.get("RBI_STAGING_ACCOUNTS_JSON")
    data_dir_value = env.get("RBI_DATA_DIR")
    if not raw_accounts or not data_dir_value:
        _fail("STAGING_SECRET_OR_DATA_DIR_MISSING")
    accounts_path = None
    try:
        data_dir = Path(data_dir_value)
        data_dir.mkdir(parents=True, exist_ok=True)
        data_dir.chmod(0o700)
        parsed = json.loads(raw_accounts)
        if not isinstance(parsed, list) or not parsed:
            _fail("STAGING_ACCOUNTS_INVALID")
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix="rbi-staging-accounts-", suffix=".json", delete=False
        ) as stream:
            json.dump(parsed, stream)
            accounts_path = Path(stream.name)
        accounts_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        configured_accounts(accounts_path)
    except (OSError, TypeError, ValueError, UnicodeError):
        if accounts_path is not None:
            accounts_path.unlink(missing_ok=True)
        _fail("STAGING_ACCOUNTS_INVALID")
    env["RBI_ACCOUNTS_FILE"] = str(accounts_path)
    env.pop("RBI_STAGING_ACCOUNTS_JSON", None)
    return accounts_path


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        _fail("STAGING_COMMAND_MISSING")
    accounts_path = prepare_environment()
    try:
        process = subprocess.Popen(argv)

        def forward(signum, _frame):
            process.send_signal(signum)

        signal.signal(signal.SIGTERM, forward)
        signal.signal(signal.SIGINT, forward)
        return process.wait()
    except OSError:
        _fail("STAGING_COMMAND_INVALID")
    finally:
        accounts_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
