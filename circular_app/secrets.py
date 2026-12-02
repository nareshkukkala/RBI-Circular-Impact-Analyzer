"""Fail-closed contracts for provider-injected operational secrets.

The provider resolves secret references before a process starts.  Application
code receives only the selected value, validates the contract metadata, and
never logs or serializes the value.  Runtime refresh is deliberately not
supported: rotation creates a new provider version and replaces the task.
"""

from dataclasses import dataclass, field
import os
import re


class ManagedSecretError(ValueError):
    """A managed-secret contract cannot be satisfied safely."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


ENVIRONMENTS = frozenset({"development", "test", "staging", "production"})
SECRET_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
SAFE_HEALTH_KEY = re.compile(r"/?[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")


@dataclass(frozen=True)
class ManagedSecret:
    """A value resolved by the provider; repr intentionally excludes value."""

    name: str
    value: str = field(repr=False)
    version: str | None = None


@dataclass(frozen=True)
class SecretContract:
    environment: str
    namespace: str
    version: str
    rotation_mode: str

    @classmethod
    def from_env(cls, env=None, *, required=False):
        env = os.environ if env is None else env
        environment = env.get("RBI_ENVIRONMENT", "development")
        if not isinstance(environment, str):
            raise ManagedSecretError("SECRET_ENVIRONMENT_INVALID")
        environment = environment.strip().lower()
        if environment not in ENVIRONMENTS:
            raise ManagedSecretError("SECRET_ENVIRONMENT_INVALID")
        if not required and environment not in {"staging", "production"}:
            return None
        namespace = env.get("RBI_SECRET_NAMESPACE")
        version = env.get("RBI_SECRET_CONTRACT_VERSION")
        rotation_mode = env.get("RBI_SECRET_ROTATION_MODE")
        if not all(isinstance(value, str) and value.strip() for value in (namespace, version, rotation_mode)):
            raise ManagedSecretError("SECRET_CONTRACT_MISSING")
        namespace = namespace.strip().lower()
        version = version.strip()
        rotation_mode = rotation_mode.strip().lower()
        if namespace != environment:
            raise ManagedSecretError("SECRET_NAMESPACE_MISMATCH")
        if version != "1" or not SECRET_VERSION.fullmatch(version):
            raise ManagedSecretError("SECRET_CONTRACT_VERSION_INVALID")
        if rotation_mode != "force-new-deployment":
            raise ManagedSecretError("SECRET_ROTATION_MODE_INVALID")
        return cls(environment, namespace, version, rotation_mode)


def require_contract(env=None):
    """Validate the production/staging contract without exposing values."""
    return SecretContract.from_env(env, required=True)


def required_value(env, name, *, minimum_length=1):
    """Return an injected value or fail with a safe, stable error code."""
    value = env.get(name)
    if not isinstance(value, str) or len(value) < minimum_length or not value.strip():
        raise ManagedSecretError("SECRET_MISSING_OR_DENIED")
    if any(ord(char) < 32 and char not in "\t\n\r" for char in value):
        raise ManagedSecretError("SECRET_MALFORMED")
    return ManagedSecret(name, value)


def required_text_value(env, name, *, minimum_length=1):
    """Return a non-blank injected text value without permitting whitespace-only data."""
    secret = required_value(env, name, minimum_length=minimum_length)
    if not secret.value.strip():
        raise ManagedSecretError("SECRET_MALFORMED")
    return secret


def rotation_evidence(
    *, secret_name, old_version, new_version, environment,
    replacement_task_id, deployment_id, health_checks, verified, revoked=False,
):
    """Build a value-free operator record for verify-before-revoke rotation."""
    if not isinstance(secret_name, str) or not SAFE_ID.fullmatch(secret_name):
        raise ManagedSecretError("SECRET_NAME_INVALID")
    if not isinstance(old_version, str) or not SECRET_VERSION.fullmatch(old_version):
        raise ManagedSecretError("SECRET_VERSION_INVALID")
    if not isinstance(new_version, str) or not SECRET_VERSION.fullmatch(new_version):
        raise ManagedSecretError("SECRET_VERSION_INVALID")
    if not isinstance(environment, str) or environment not in {"staging", "production"}:
        raise ManagedSecretError("SECRET_ENVIRONMENT_INVALID")
    if not isinstance(replacement_task_id, str) or not SAFE_ID.fullmatch(replacement_task_id):
        raise ManagedSecretError("SECRET_REPLACEMENT_ID_INVALID")
    if not isinstance(deployment_id, str) or not SAFE_ID.fullmatch(deployment_id):
        raise ManagedSecretError("SECRET_DEPLOYMENT_ID_INVALID")
    if not isinstance(health_checks, dict) or not {"/health/live", "/health/ready"} <= health_checks.keys():
        raise ManagedSecretError("SECRET_HEALTH_EVIDENCE_MISSING")
    if any(
        not isinstance(path, str) or not SAFE_HEALTH_KEY.fullmatch(path)
        or status not in {"passed", "failed"}
        for path, status in health_checks.items()
    ):
        raise ManagedSecretError("SECRET_HEALTH_EVIDENCE_INVALID")
    if old_version == new_version or not isinstance(verified, bool) or not isinstance(revoked, bool):
        raise ManagedSecretError("SECRET_ROTATION_ORDER_INVALID")
    if verified and any(status != "passed" for status in health_checks.values()):
        raise ManagedSecretError("SECRET_HEALTH_CHECK_FAILED")
    if revoked and (not verified or any(status != "passed" for status in health_checks.values())):
        raise ManagedSecretError("SECRET_ROTATION_ORDER_INVALID")
    return {
        "schema": "rbi-secret-rotation-v1",
        "environment": environment,
        "secret_name": secret_name,
        "previous_version_id": old_version,
        "new_version_id": new_version,
        "replacement_task_id": replacement_task_id,
        "deployment_id": deployment_id,
        "health_checks": dict(sorted(health_checks.items())),
        "verified": verified,
        "old_revoked": revoked,
    }
