"""Managed-secret, rotation, and leak-scan contracts."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from circular_app.backup import BackupError, managed_hmac_key
from circular_app.config import ConfigurationError, RuntimeConfig
from circular_app.delivery import DeliveryError, jira_config_from_env
from circular_app.leak_scan import LeakScanError, assert_no_leaks
from circular_app.migrations.__main__ import main as migration_main
from circular_app.secrets import ManagedSecretError, SecretContract, rotation_evidence
from circular_app.sources import Store
from circular_app.backup import create_backup, restore_backup


class SecretContractTests(unittest.TestCase):
    def contract_env(self, **extra):
        return {
            "RBI_ENVIRONMENT": "production",
            "RBI_SECRET_NAMESPACE": "production",
            "RBI_SECRET_CONTRACT_VERSION": "1",
            "RBI_SECRET_ROTATION_MODE": "force-new-deployment",
            **extra,
        }

    def runtime_env(self, root, **extra):
        data = Path(root) / "data"
        data.mkdir(mode=0o700)
        accounts = Path(root) / "accounts.json"
        accounts.write_text("[]", encoding="utf-8")
        accounts.chmod(0o600)
        return {
            **self.contract_env(),
            "RBI_DATA_DIR": str(data),
            "RBI_ACCOUNTS_FILE": str(accounts),
            "RBI_AUTH_MODE": "oidc",
            "RBI_DATABASE_URL": "postgresql://db.example.test:5432/rbi",
            "RBI_ARTIFACT_BUCKET": "rbi-production-artifacts",
            "RBI_ARTIFACT_KMS_KEY_ID": "arn:aws:kms:ap-south-1:111122223333:key/production",
            "RBI_OIDC_PROVIDER": "cognito",
            "RBI_OIDC_ISSUER": "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_example",
            "RBI_OIDC_AUDIENCE": "production-client",
            "RBI_OIDC_REVOCATION_FILE": str(data / "revoked.json"),
            **extra,
        }

    def test_required_secret_contract_and_safe_rotation_order(self):
        contract = SecretContract.from_env(self.contract_env(), required=True)
        self.assertEqual(contract.namespace, "production")
        evidence = rotation_evidence(
            secret_name="database", old_version="version-old", new_version="version-new",
            environment="production", replacement_task_id="task-123", deployment_id="deploy-123",
            health_checks={"/health/live": "passed", "/health/ready": "passed", "synthetic": "passed"},
            verified=True, revoked=True,
        )
        self.assertEqual(evidence["new_version_id"], "version-new")
        self.assertEqual(evidence["replacement_task_id"], "task-123")
        with self.assertRaises(ManagedSecretError) as error:
            rotation_evidence(
                secret_name="database", old_version="version-old", new_version="version-new",
                environment="production", replacement_task_id="task-123", deployment_id="deploy-123",
                health_checks={"/health/live": "failed", "/health/ready": "passed"}, verified=False, revoked=True,
            )
        self.assertEqual(error.exception.code, "SECRET_ROTATION_ORDER_INVALID")

    def test_production_missing_storage_secret_fails_without_local_fallback(self):
        with TemporaryDirectory() as temp:
            values = self.runtime_env(temp)
            for removed in ("RBI_DATABASE_URL", "RBI_ARTIFACT_BUCKET"):
                with self.subTest(removed=removed), self.assertRaises(ConfigurationError):
                    RuntimeConfig.from_env({key: value for key, value in values.items() if key != removed})
            with self.assertRaises(ConfigurationError):
                RuntimeConfig.from_env({**values, "RBI_SECRET_NAMESPACE": "staging"})

    def test_managed_jira_credentials_require_version_and_never_echo_token(self):
        values = {
            **self.contract_env(), "RBI_JIRA_ENABLED": "1",
            "RBI_JIRA_BASE_URL": "https://example.atlassian.net", "RBI_JIRA_PROJECT": "PROJ",
            "RBI_JIRA_ISSUE_TYPE": "Story", "RBI_JIRA_CREDENTIALS_JSON": json.dumps({
                "email": "operator@example.com", "api_token": "managed-token-value",
            }), "RBI_JIRA_CREDENTIAL_VERSION": "version-new",
        }
        config = jira_config_from_env(values)
        self.assertEqual(config.credential_version, "version-new")
        self.assertEqual(config.email, "operator@example.com")
        with self.assertRaises(DeliveryError) as error:
            jira_config_from_env({key: value for key, value in values.items() if key != "RBI_JIRA_CREDENTIAL_VERSION"})
        self.assertNotIn("managed-token-value", str(error.exception))
        with self.assertRaises(DeliveryError):
            jira_config_from_env({"RBI_ENVIRONMENT": "production", "RBI_JIRA_ENABLED": "1", "RBI_JIRA_API_TOKEN": "legacy-token"})
        with self.assertRaises(DeliveryError):
            jira_config_from_env({**values, "RBI_SECRET_NAMESPACE": "staging"})

    def test_managed_migrations_require_database_and_encrypted_storage(self):
        environment = {
            "RBI_ENVIRONMENT": "production", "RBI_SECRET_NAMESPACE": "production",
            "RBI_SECRET_CONTRACT_VERSION": "1", "RBI_SECRET_ROTATION_MODE": "force-new-deployment",
            "RBI_DATABASE_URL": "postgresql://db.example.test:5432/rbi",
        }
        with patch.dict(os.environ, environment, clear=False):
            self.assertEqual(migration_main(["--validate-only"]), 2)
        with patch.dict(os.environ, {**environment, "RBI_SECRET_NAMESPACE": "staging",
                                    "RBI_ARTIFACT_BUCKET": "rbi-prod-artifacts",
                                    "RBI_ARTIFACT_KMS_KEY_ID": "arn:aws:kms:ap-south-1:111122223333:key/prod"}, clear=False):
            self.assertEqual(migration_main(["--validate-only"]), 2)

    def test_backup_key_is_provider_injected_and_revocation_fails_closed(self):
        old = managed_hmac_key({"RBI_BACKUP_HMAC_KEY": "old-backup-key-value"})
        new = managed_hmac_key({"RBI_BACKUP_HMAC_KEY": "new-backup-key-value"})
        self.assertNotEqual(old, new)
        with self.assertRaises(BackupError):
            managed_hmac_key({})
        with self.assertRaises(BackupError):
            managed_hmac_key({"RBI_ENVIRONMENT": "production", "RBI_SECRET_NAMESPACE": "staging",
                              "RBI_SECRET_CONTRACT_VERSION": "1", "RBI_SECRET_ROTATION_MODE": "force-new-deployment",
                              "RBI_BACKUP_HMAC_KEY": "new-backup-key-value"})
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = Store(root / "source.sqlite3")
            source.save("https://rbi.org.in/secret-scan", "https://rbi.org.in/secret-scan", "RBI", "text/html", b"safe evidence")
            bundle = root / "backup"
            create_backup(source.path, bundle, old)
            with self.assertRaises(BackupError) as error:
                restore_backup(bundle, root / "restored.sqlite3", "incident_recovery", new)
            self.assertNotIn("old-backup-key-value", str(error.exception))

    def test_leak_scan_returns_only_redacted_findings(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            safe = root / "telemetry.json"
            safe.write_text('{"event":"ok","outcome":"failed"}\n', encoding="utf-8")
            self.assertEqual(assert_no_leaks((safe,))["findings"], 0)
            leaked = root / "audit.log"
            leaked.write_text('api_token = "this-is-a-secret-value"\n', encoding="utf-8")
            with self.assertRaises(LeakScanError) as error:
                assert_no_leaks((leaked,))
            self.assertNotIn("this-is-a-secret-value", str(error.exception))
            self.assertIn("audit:credential-assignment", error.exception.findings[0].category)

    def test_leak_scan_covers_json_bytes_and_all_evidence_surface_categories(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            surfaces = ("artifacts", "logs", "telemetry", "backups", "transfers", "audit-fixtures", "image-manifests")
            files = []
            for surface in surfaces:
                directory = root / surface
                directory.mkdir()
                target = directory / ("manifest.json" if surface == "image-manifests" else "evidence.json")
                target.write_text(json.dumps({"marker": "synthetic-marker"}), encoding="utf-8")
                files.append(target)
            binary = root / "artifacts" / "object.bin"
            binary.write_bytes(b"prefix\x00synthetic-marker\x00suffix")
            files.append(binary)
            with self.assertRaises(LeakScanError) as error:
                assert_no_leaks(files, markers=("synthetic-marker",))
            self.assertTrue(error.exception.findings)
            self.assertNotIn("synthetic-marker", str(error.exception))


if __name__ == "__main__":
    unittest.main()
