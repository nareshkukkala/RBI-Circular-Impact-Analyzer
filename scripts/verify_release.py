#!/usr/bin/env python3
"""Run deterministic release and rollback-contract checks without provider writes."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMPLATE = ROOT / "deployment" / "staging" / "template.json"
SHA256 = re.compile(r"^sha256:[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
ECR_DIGEST = re.compile(
    r"^(?P<account>[0-9]{12})\.dkr\.ecr\.ap-south-1\.amazonaws\.com/"
    r"[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}$"
)
LOCK_LINE = re.compile(
    r"^(?P<name>[A-Za-z0-9_.-]+)==(?P<version>[^\s]+) "
    r"(?P<hashes>--hash=sha256:[0-9a-f]{64}(?:\s+--hash=sha256:[0-9a-f]{64})*)$"
)
ALLOWED_LOCK_OPTIONS = frozenset({"--only-binary=:all:"})
EXPECTED_LOCK_LINES = {
    "requirements-prod.lock": (
        "gunicorn==27.0.1 --hash=sha256:378b26b9a38adcf4592f28828233c1716acc55e833ea06bf48719782efaa0d10",
        "psycopg==3.3.9 --hash=sha256:d2d7d04a1ce6dab4f5b27316bea3b52585cafa2f2d631e5b09dd69823f5c26f6",
        "psycopg-binary==3.3.9 --hash=sha256:b36b1f1488843301af90a25b135dd4373a9835c4df185e564f14e6565220c353 --hash=sha256:0953c1b94c73f97efce5b8fb1dad85cf5e4085b94902e439e27e6805ebc8be99 --hash=sha256:a99f0b9a19ed7a56bf5d6776456b8f15f5364db8853b0f5d184db394a45c391d --hash=sha256:180e4a99904d7a77f826fbb6dd16834bb3313675d8a6f055e39742fda00c33dc --hash=sha256:509affcdeeafd86077bdf037aa40e809989b935708e902613cd67f317c55fec6",
        "boto3==1.44.16 --hash=sha256:2cb7e76959733cdf5cc00feaf8de11c97d53e70a33bfdcb10f10ab46d9fa0a7b",
        "botocore==1.44.16 --hash=sha256:ce4214fde5f76d3a154284cd9476c31cbaf36d744215bfde31b2b0a5fbcce385",
        "jmespath==1.1.0 --hash=sha256:a5663118de4908c91729bea0acadca56526eb2698e83de10cd116ae0f4e97c64",
        "s3transfer==0.19.3 --hash=sha256:24eb7535804306355e31c952a90022bf5b2f9d760f9a11062c7493a217c08553",
        "python-dateutil==2.9.0.post0 --hash=sha256:a8b2bc7bffae282281c8140a97d3aa9c14da0b136dfe83f850eea9a5f7470427",
        "six==1.17.0 --hash=sha256:4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274",
        "urllib3==2.8.0 --hash=sha256:0cf3cae568d36aa9576b28dfb35f11328f1cb974ca7647d9475ebb86c75ac6e3",
        "typing-extensions==4.15.0 --hash=sha256:f0fa19c6845758ab08074a0cfa8b7aecb71c999ca73d62883bc25cc018c4e548",
    ),
    "requirements-build.lock": (
        "setuptools==84.1.0 --hash=sha256:5231689c6ac8156cd155cfb98c3fd6fb252c3e7e9bd3d78b64d3c55f132624c9",
        "wheel==0.46.2 --hash=sha256:33ae60725d69eaa249bc1982e739943c23b34b58d51f1cb6253453773aca6e65",
        "packaging==26.4 --hash=sha256:81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2",
    ),
}


class ReleaseVerificationError(ValueError):
    """A safe, code-only failure that is suitable for CI output."""

    def __init__(self, code, fields=()):
        self.code = code
        self.fields = tuple(fields)
        super().__init__(code)


def _read(path, code):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ReleaseVerificationError(code) from exc


def _parse_project_metadata():
    text = _read(ROOT / "pyproject.toml", "RELEASE_METADATA_MISSING")
    requires = re.search(r'^requires-python\s*=\s*"([^"]+)"$', text, re.MULTILINE)
    dependency_block = re.search(r"dependencies\s*=\s*\[(.*?)\]", text, re.DOTALL)
    build_block = re.search(r"requires\s*=\s*\[(.*?)\]", text, re.DOTALL)
    if not requires or not dependency_block or not build_block:
        raise ReleaseVerificationError("RELEASE_METADATA_INVALID")
    dependencies = re.findall(r'"([^"]+)"', dependency_block.group(1))
    build_dependencies = re.findall(r'"([^"]+)"', build_block.group(1))
    if requires.group(1) != ">=3.10,<3.14":
        raise ReleaseVerificationError("RELEASE_PYTHON_RANGE_INVALID")
    return dependencies, build_dependencies


def _lock_requirements(path, code):
    lines = _read(path, code).splitlines()
    requirements = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("--"):
            if stripped not in ALLOWED_LOCK_OPTIONS:
                raise ReleaseVerificationError("RELEASE_LOCK_OPTION_INVALID")
            continue
        match = LOCK_LINE.fullmatch(stripped)
        if not match:
            raise ReleaseVerificationError("RELEASE_LOCK_ENTRY_INVALID")
        requirements.append((match.group("name"), match.group("version"), stripped))
    if not requirements:
        raise ReleaseVerificationError("RELEASE_LOCK_EMPTY")
    return requirements


def _names(requirements):
    return [name.lower().replace("_", "-") for name, _version, _line in requirements]


def _dependency_name(requirement):
    match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^\s]+)", requirement)
    if not match:
        raise ReleaseVerificationError("RELEASE_DEPENDENCY_UNPINNED")
    return match.group(1).lower().replace("_", "-"), match.group(2)


def verify_dependency_integrity():
    dependencies, build_dependencies = _parse_project_metadata()
    production = _lock_requirements(ROOT / "requirements-prod.lock", "RELEASE_PRODUCTION_LOCK_MISSING")
    build = _lock_requirements(ROOT / "requirements-build.lock", "RELEASE_BUILD_LOCK_MISSING")
    expected_production = [_dependency_name(item) for item in dependencies]
    expected_build = [_dependency_name(item) for item in build_dependencies]
    actual_production = [(name.lower().replace("_", "-"), version) for name, version, _line in production]
    actual_build = [(name.lower().replace("_", "-"), version) for name, version, _line in build]
    if actual_production != expected_production:
        raise ReleaseVerificationError("RELEASE_PRODUCTION_LOCK_MISMATCH")
    if actual_build != expected_build:
        raise ReleaseVerificationError("RELEASE_BUILD_LOCK_MISMATCH")
    for _name, _version, line in production + build:
        if not re.search(r"--hash=sha256:[0-9a-f]{64}", line):
            raise ReleaseVerificationError("RELEASE_LOCK_HASH_MISSING")
    for path, requirements in (("requirements-prod.lock", production), ("requirements-build.lock", build)):
        actual_lines = tuple(line for _name, _version, line in requirements)
        if actual_lines != EXPECTED_LOCK_LINES[path]:
            raise ReleaseVerificationError("RELEASE_LOCK_HASH_OR_ENTRY_CHANGED")
    if _read(ROOT / "runtime.txt", "RELEASE_RUNTIME_MARKER_MISSING") != "3.10.11\n":
        raise ReleaseVerificationError("RELEASE_RUNTIME_MARKER_INVALID")


def _safe_contract_files():
    return (
        TEMPLATE,
        ROOT / "deployment" / "staging" / "RUNBOOK.md",
        ROOT / "deployment" / "staging" / "ROLLBACK.md",
        ROOT / ".github" / "workflows" / "ci.yml",
    )


def verify_security_contract():
    forbidden = (
        "RBI_JIRA_ENABLED=1",
        "password123",
        "fixture-secret",
        "client_secret_value",
        "secretstring\": \"",
    )
    for path in _safe_contract_files():
        content = _read(path, "RELEASE_SECURITY_FILE_MISSING").lower()
        if any(marker.lower() in content for marker in forbidden):
            raise ReleaseVerificationError("RELEASE_SECRET_CONTRACT_FAILED")
    runbook = _read(ROOT / "deployment" / "staging" / "RUNBOOK.md", "RELEASE_SECURITY_FILE_MISSING").casefold()
    for marker in ("security acceptance", "provider-backed evidence", "mandatory control", "cross-tenant",
                   "recovery and pilot performance gate", "controlled pilot release decision",
                   "sequentially", "external-write-stop", "rpo", "rto", "draft p50/p95"):
        if marker not in runbook:
            raise ReleaseVerificationError("RELEASE_SECURITY_RUNBOOK_CONTRACT_FAILED")
    try:
        from circular_app.leak_scan import LeakScanError, assert_no_leaks, release_surfaces
        assert_no_leaks(release_surfaces(ROOT))
    except LeakScanError as exc:
        raise ReleaseVerificationError("RELEASE_LEAK_SCAN_FAILED") from exc


def verify_staging_manifest():
    try:
        sys.path.insert(0, str(ROOT))
        from deployment.staging.validate import validate_manifest

        validate_manifest(TEMPLATE)
    except ReleaseVerificationError:
        raise
    except Exception as exc:
        raise ReleaseVerificationError("RELEASE_STAGING_PREFLIGHT_FAILED") from exc


def verify_ci_contract():
    workflow = _read(ROOT / ".github" / "workflows" / "ci.yml", "RELEASE_WORKFLOW_MISSING")
    required = (
        "pull_request",
        "branches: [main]",
        "requirements-build.lock",
        "requirements-prod.lock",
        "python -m pip install --require-hashes -r requirements-build.lock",
        "python -m pip install --require-hashes -r requirements-prod.lock",
        "tests.test_release",
        "postgres:16",
        "tests.test_postgres_integration",
        "RBI_TEST_POSTGRES_URL",
        "python -m unittest discover -s tests",
        "python scripts/scan_leaks.py",
        "compileall",
        "scripts/verify_release.py",
        "deployment.staging.validate",
        "--no-deps --no-build-isolation .",
        "github.event.pull_request.base.sha",
        "git diff --check \"$range\"",
    )
    if any(fragment not in workflow for fragment in required):
        raise ReleaseVerificationError("RELEASE_WORKFLOW_CONTRACT_FAILED")
    if not re.search(r"actions/checkout@[0-9a-f]{40}", workflow) or not re.search(r"actions/setup-python@[0-9a-f]{40}", workflow):
        raise ReleaseVerificationError("RELEASE_WORKFLOW_ACTION_NOT_PINNED")
    if re.search(r"(?i)(aws\s+cloudformation\s+(deploy|execute-change-set)|docker\s+push)", workflow):
        raise ReleaseVerificationError("RELEASE_WORKFLOW_HAS_SIDE_EFFECT")


def verify_packaged_callable():
    """Build a wheel and import its WSGI callable from an isolated temp directory."""
    with tempfile.TemporaryDirectory(prefix="rbi-release-") as temp:
        temp_root = Path(temp)
        wheel_dir = temp_root / "wheel"
        wheel_dir.mkdir()
        try:
            built = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "wheel",
                    "--no-deps",
                    "--no-build-isolation",
                    str(ROOT),
                    "--wheel-dir",
                    str(wheel_dir),
                ],
                cwd=temp_root,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ReleaseVerificationError("RELEASE_PACKAGE_BUILD_FAILED") from exc
        if built.returncode != 0:
            raise ReleaseVerificationError("RELEASE_PACKAGE_BUILD_FAILED")
        wheels = list(wheel_dir.glob("*.whl"))
        if len(wheels) != 1:
            raise ReleaseVerificationError("RELEASE_PACKAGE_COUNT_INVALID")
        try:
            with zipfile.ZipFile(wheels[0]) as archive:
                names = archive.namelist()
                if "circular_app/wsgi.py" not in names:
                    raise ReleaseVerificationError("RELEASE_WSGI_NOT_PACKAGED")
                metadata_name = next(name for name in names if name.endswith(".dist-info/METADATA"))
                metadata = archive.read(metadata_name).decode("utf-8")
        except (OSError, KeyError, StopIteration, UnicodeError, zipfile.BadZipFile) as exc:
            raise ReleaseVerificationError("RELEASE_PACKAGE_METADATA_INVALID") from exc
        if "Requires-Python: <3.14,>=3.10" not in metadata or "Requires-Dist: gunicorn==27.0.1" not in metadata:
            raise ReleaseVerificationError("RELEASE_PACKAGE_METADATA_INVALID")

        data_dir = temp_root / "data"
        data_dir.mkdir()
        data_dir.chmod(0o700)
        accounts_file = temp_root / "accounts.json"
        accounts_file.write_text(
            '[{"name":"analyst","role":"analyst","password":"safe-password-123","entities":null}]',
            encoding="utf-8",
        )
        accounts_file.chmod(0o600)
        target = temp_root / "target"
        target.mkdir()
        try:
            installed = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--no-deps", "--target", str(target), str(wheels[0])],
                cwd=temp_root,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ReleaseVerificationError("RELEASE_WSGI_INSTALL_FAILED") from exc
        if installed.returncode != 0:
            raise ReleaseVerificationError("RELEASE_WSGI_INSTALL_FAILED")
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(target)
        environment["RBI_DATA_DIR"] = str(data_dir)
        environment["RBI_ACCOUNTS_FILE"] = str(accounts_file)
        environment["RBI_ENVIRONMENT"] = "test"
        environment["RBI_AUTH_MODE"] = "local"
        try:
            imported = subprocess.run(
                [sys.executable, "-c", "import circular_app.wsgi; assert circular_app.wsgi.app"],
                cwd=temp_root,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ReleaseVerificationError("RELEASE_WSGI_IMPORT_FAILED") from exc
        if imported.returncode != 0:
            raise ReleaseVerificationError("RELEASE_WSGI_IMPORT_FAILED")


ROLLBACK_FIELDS = (
    "artifact_image_uri",
    "configuration_digest",
    "configuration_parameters_file",
    "release_commit",
    "stack_name",
    "region",
    "retained_resources",
    "execute",
    "probe_correlation_id",
)
RETAINED_RESOURCES = frozenset({"StagingBucket", "StagingDatabase", "StagingKey"})
ROLLBACK_PARAMETER_KEYS = frozenset({
    "ArtifactImageUri", "StagingDeploymentApproval", "StagingEnvironmentMarker",
    "StagingAccountId", "ProductionAccountId", "StagingOrigin", "ProductionOrigin",
    "StagingAccountsSecretArn", "StagingDatabaseSecretArn",
    "StagingOidcSecretArn", "CertificateArn", "StagingHostedZoneId", "VpcCidr",
    "PublicSubnetOneCidr", "PublicSubnetTwoCidr", "PrivateSubnetOneCidr",
    "PrivateSubnetTwoCidr", "AvailabilityZoneOne", "AvailabilityZoneTwo",
    "WebDesiredCount", "WorkerDesiredCount", "WorkerCommand", "DbInstanceClass",
})


def _inside(path, parent):
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def validate_rollback_pair(path):
    """Validate an external, non-secret previous release/configuration pair."""
    try:
        pair = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise ReleaseVerificationError("ROLLBACK_PAIR_INVALID") from exc
    if not isinstance(pair, dict) or any(field not in pair for field in ROLLBACK_FIELDS):
        raise ReleaseVerificationError("ROLLBACK_PAIR_FIELDS_MISSING")
    artifact = pair["artifact_image_uri"]
    artifact_match = ECR_DIGEST.fullmatch(artifact) if isinstance(artifact, str) else None
    if not artifact_match:
        raise ReleaseVerificationError("ROLLBACK_ARTIFACT_NOT_IMMUTABLE")
    if not isinstance(pair["configuration_digest"], str) or not SHA256.fullmatch(pair["configuration_digest"]):
        raise ReleaseVerificationError("ROLLBACK_CONFIGURATION_DIGEST_INVALID")
    if not isinstance(pair["release_commit"], str) or not COMMIT.fullmatch(pair["release_commit"]):
        raise ReleaseVerificationError("ROLLBACK_COMMIT_INVALID")
    if pair["region"] != "ap-south-1" or not isinstance(pair["stack_name"], str) or not re.fullmatch(r"[a-zA-Z0-9-]{1,128}", pair["stack_name"]):
        raise ReleaseVerificationError("ROLLBACK_TARGET_INVALID")
    if pair["execute"] is not False:
        raise ReleaseVerificationError("ROLLBACK_EXECUTION_NOT_ALLOWED")
    if not isinstance(pair["probe_correlation_id"], str) or not SAFE_IDENTIFIER.fullmatch(pair["probe_correlation_id"]):
        raise ReleaseVerificationError("ROLLBACK_CORRELATION_INVALID")
    retained = pair["retained_resources"]
    if not isinstance(retained, list) or not all(isinstance(resource, str) for resource in retained):
        raise ReleaseVerificationError("ROLLBACK_DATA_RETENTION_INVALID")
    if not RETAINED_RESOURCES.issubset(retained):
        raise ReleaseVerificationError("ROLLBACK_DATA_RETENTION_INVALID")
    if any("delete" in str(resource).lower() or "replace" in str(resource).lower() for resource in retained):
        raise ReleaseVerificationError("ROLLBACK_DATA_RETENTION_INVALID")

    parameter_reference = pair["configuration_parameters_file"]
    if not isinstance(parameter_reference, str):
        raise ReleaseVerificationError("ROLLBACK_PARAMETERS_PATH_INVALID")
    parameter_path = Path(parameter_reference)
    if not parameter_path.is_absolute() or _inside(parameter_path.resolve(), ROOT):
        raise ReleaseVerificationError("ROLLBACK_PARAMETERS_PATH_INVALID")
    try:
        parameter_bytes = parameter_path.read_bytes()
        parameters = json.loads(parameter_bytes.decode("utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise ReleaseVerificationError("ROLLBACK_PARAMETERS_INVALID") from exc
    if not isinstance(parameters, dict) or set(parameters) - ROLLBACK_PARAMETER_KEYS:
        raise ReleaseVerificationError("ROLLBACK_PARAMETERS_NOT_SAFE")
    if any(not isinstance(key, str) or not isinstance(value, str) for key, value in parameters.items()):
        raise ReleaseVerificationError("ROLLBACK_PARAMETERS_NOT_SAFE")
    if any("\n" in value or "\r" in value for value in parameters.values()):
        raise ReleaseVerificationError("ROLLBACK_PARAMETERS_NOT_SAFE")
    if any(key.lower().endswith(("password", "token", "secretvalue", "clientsecret", "apikey")) for key in parameters):
        raise ReleaseVerificationError("ROLLBACK_PARAMETERS_NOT_SAFE")
    staging_account = parameters.get("StagingAccountId")
    if not isinstance(staging_account, str) or not re.fullmatch(r"[0-9]{12}", staging_account):
        raise ReleaseVerificationError("ROLLBACK_STAGING_ACCOUNT_INVALID")
    if artifact_match.group("account") != staging_account:
        raise ReleaseVerificationError("ROLLBACK_ARTIFACT_ACCOUNT_INVALID")
    parameter_artifact = parameters.get("ArtifactImageUri")
    if parameter_artifact != artifact:
        raise ReleaseVerificationError("ROLLBACK_ARTIFACT_PAIR_MISMATCH")
    actual_digest = "sha256:" + hashlib.sha256(parameter_bytes).hexdigest()
    if actual_digest != pair["configuration_digest"]:
        raise ReleaseVerificationError("ROLLBACK_PAIR_MISMATCH")
    return pair


def verify_release():
    verify_dependency_integrity()
    verify_security_contract()
    verify_ci_contract()
    verify_staging_manifest()
    verify_packaged_callable()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if len(args) == 2 and args[0] == "--rollback-pair":
            validate_rollback_pair(args[1])
            print("ROLLBACK_PREPARED checks=pair,configuration,data-retention,no-execute")
            return 0
        if args:
            print("RELEASE_VERIFY_FAILED code=USAGE", file=sys.stderr)
            return 2
        verify_release()
    except ReleaseVerificationError as exc:
        print(f"RELEASE_VERIFY_FAILED code={exc.code}", file=sys.stderr)
        return 2
    print("RELEASE_VERIFY_OK checks=dependency,package,wsgi,staging,security,ci")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
