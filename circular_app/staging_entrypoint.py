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
from .secrets import ManagedSecretError, SecretContract


def _fail(code):
    raise SystemExit(f"STAGING_STARTUP_FAILED code={code}")


def prepare_environment(env=None):
    """Materialize staging account and hosted-identity configuration safely."""
    env = os.environ if env is None else env
    if env.get("RBI_ENVIRONMENT") == "staging":
        try:
            SecretContract.from_env(env, required=True)
        except ManagedSecretError:
            _fail("STAGING_SECRET_CONTRACT_INVALID")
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
    raw_oidc = env.get("RBI_STAGING_OIDC_SECRET_ARN", "")
    if not isinstance(raw_oidc, str) or not raw_oidc.lstrip().startswith("{"):
        accounts_path.unlink(missing_ok=True)
        _fail("STAGING_OIDC_CONFIG_INVALID")
    try:
        oidc = json.loads(raw_oidc)
        if not isinstance(oidc, dict):
            raise ValueError
        required = {"issuer", "audience", "revocation_file"}
        if not required <= oidc.keys() or any(not isinstance(oidc[key], str) or not oidc[key].strip() for key in required):
            raise ValueError
        if "jwks_url" in oidc and (not isinstance(oidc["jwks_url"], str) or not oidc["jwks_url"].strip()):
            raise ValueError
        expected_issuer = env.get("RBI_OIDC_ISSUER")
        expected_audience = env.get("RBI_OIDC_AUDIENCE")
        if (expected_issuer is not None and oidc["issuer"] != expected_issuer
                or expected_audience is not None and oidc["audience"] != expected_audience):
            raise ValueError
        env["RBI_AUTH_MODE"] = "oidc"
        env["RBI_OIDC_PROVIDER"] = "cognito"
        env["RBI_OIDC_ISSUER"] = oidc["issuer"]
        env["RBI_OIDC_AUDIENCE"] = oidc["audience"]
        if "jwks_url" in oidc:
            env["RBI_OIDC_JWKS_URL"] = oidc["jwks_url"]
        env["RBI_OIDC_REVOCATION_FILE"] = oidc["revocation_file"]
        env.pop("RBI_STAGING_OIDC_SECRET_ARN", None)
    except (TypeError, ValueError, UnicodeError):
        accounts_path.unlink(missing_ok=True)
        _fail("STAGING_OIDC_CONFIG_INVALID")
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
