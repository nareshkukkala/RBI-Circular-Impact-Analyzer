"""Static safety checks for the declarative staging deployment boundary."""

import copy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from circular_app.staging_entrypoint import main, prepare_environment
from deployment.staging.validate import StagingConfigurationError, from_env, validate_manifest


ROOT = Path(__file__).parent.parent
TEMPLATE_PATH = ROOT / "deployment" / "staging" / "template.json"


class StagingDeploymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
        cls.parameters = cls.template["Parameters"]
        cls.resources = cls.template["Resources"]

    def test_template_is_staging_only_and_region_bound(self):
        metadata = self.template["Metadata"]
        self.assertEqual(metadata["Environment"], "staging")
        self.assertEqual(metadata["Region"], "ap-south-1")
        self.assertTrue(metadata["SyntheticFixturesOnly"])
        self.assertEqual(metadata["Jira"], "disabled")
        self.assertIn("MumbaiOnly", self.template["Rules"])
        self.assertIn("AccountBoundary", self.template["Rules"])

    def test_secret_inputs_are_references_without_defaults_or_values(self):
        secret_names = {"StagingAccountsSecretArn", "StagingDatabaseSecretArn", "StagingOidcSecretArn", "StagingJiraCredentialsArn"}
        for name in secret_names:
            parameter = self.parameters[name]
            self.assertTrue(parameter["NoEcho"], name)
            self.assertNotIn("Default", parameter, name)
            self.assertIn("secretsmanager:ap-south-1", parameter["AllowedPattern"], name)
            self.assertIn("staging", parameter["AllowedPattern"], name)
        serialized = TEMPLATE_PATH.read_text(encoding="utf-8").lower()
        for forbidden in ("safe-password", "api_token", "password123", "client_secret_value"):
            self.assertNotIn(forbidden, serialized)

    def test_network_and_data_services_are_private_and_encrypted(self):
        bucket = self.resources["StagingBucket"]["Properties"]
        self.assertEqual(bucket["VersioningConfiguration"]["Status"], "Enabled")
        self.assertTrue(all(bucket["PublicAccessBlockConfiguration"].values()))
        self.assertEqual(
            bucket["BucketEncryption"]["ServerSideEncryptionConfiguration"][0]["ServerSideEncryptionByDefault"]["SSEAlgorithm"],
            "aws:kms",
        )
        database = self.resources["StagingDatabase"]["Properties"]
        self.assertEqual(database["EngineVersion"], "16")
        self.assertFalse(database["PubliclyAccessible"])
        self.assertTrue(database["StorageEncrypted"])
        self.assertEqual(database["VPCSecurityGroups"], [{"Fn::GetAtt": ["DatabaseSecurityGroup", "GroupId"]}])
        for queue_name in ("StagingQueue", "StagingDeadLetterQueue"):
            self.assertEqual(self.resources[queue_name]["Properties"]["KmsMasterKeyId"], {"Ref": "StagingKey"})

    def test_web_and_worker_are_separate_private_services(self):
        web = self.resources["WebTaskDefinition"]["Properties"]
        worker = self.resources["WorkerTaskDefinition"]["Properties"]
        self.assertNotEqual(web["Family"], worker["Family"])
        self.assertIn("circular_app.wsgi:app", web["ContainerDefinitions"][0]["Command"])
        self.assertEqual(worker["ContainerDefinitions"][0]["Command"], {"Ref": "WorkerCommand"})
        self.assertEqual(self.parameters["WorkerCommand"]["Default"], "python,-m,circular_app.worker")
        for service_name in ("WebService", "WorkerService"):
            network = self.resources[service_name]["Properties"]["NetworkConfiguration"]["AwsvpcConfiguration"]
            self.assertEqual(network["AssignPublicIp"], "DISABLED")
        listener = self.resources["HttpsListener"]["Properties"]
        self.assertEqual(listener["Protocol"], "HTTPS")
        self.assertEqual(self.resources["HttpRedirectListener"]["Properties"]["DefaultActions"][0]["Type"], "redirect")
        self.assertIn("/health/ready", self.resources["WebTargetGroup"]["Properties"]["HealthCheckPath"])
        self.assertIn("/health/ready", web["ContainerDefinitions"][0]["HealthCheck"]["Command"][-1])
        self.assertIn("RBI_DATABASE_URL", [secret["Name"] for secret in web["ContainerDefinitions"][0]["Secrets"]])
        self.assertIn("RBI_DATABASE_URL", [secret["Name"] for secret in worker["ContainerDefinitions"][0]["Secrets"]])
        self.assertIn("RBI_STAGING_ACCOUNTS_JSON", [secret["Name"] for secret in web["ContainerDefinitions"][0]["Secrets"]])
        self.assertIn("RBI_JIRA_CREDENTIALS_JSON", [secret["Name"] for secret in web["ContainerDefinitions"][0]["Secrets"]])
        for task in (web, worker):
            environment = {item["Name"]: item["Value"] for item in task["ContainerDefinitions"][0]["Environment"]}
            self.assertEqual(environment.get("RBI_AUTH_MODE"), "oidc" if task is web else None)
            self.assertEqual(environment["RBI_ARTIFACT_BUCKET"], {"Ref": "StagingBucket"})
            self.assertEqual(environment["RBI_ARTIFACT_KMS_KEY_ID"], {"Fn::GetAtt": ["StagingKey", "Arn"]})
            self.assertEqual(environment["RBI_SECRET_NAMESPACE"], "staging")
            self.assertEqual(environment["RBI_SECRET_CONTRACT_VERSION"], "1")
            self.assertEqual(environment["RBI_SECRET_ROTATION_MODE"], "force-new-deployment")
        web_environment = {item["Name"]: item["Value"] for item in web["ContainerDefinitions"][0]["Environment"]}
        self.assertEqual(web_environment["RBI_OIDC_ISSUER"], {"Fn::Sub": "https://cognito-idp.${AWS::Region}.amazonaws.com/${StagingUserPool}"})
        self.assertEqual(web_environment["RBI_OIDC_AUDIENCE"], {"Ref": "StagingUserPoolClient"})
        self.assertIn("StagingUserPool", json.dumps(web_environment["RBI_OIDC_ISSUER"]))
        self.assertEqual(web_environment["RBI_JIRA_SANDBOX_ALLOWLIST"], {"Ref": "StagingJiraSandboxAllowlist"})
        self.assertEqual(web_environment["RBI_JIRA_SECRET_REFERENCE"], {"Ref": "StagingJiraReference"})
        self.assertEqual(web_environment["RBI_JIRA_CREDENTIAL_VERSION"], {"Ref": "StagingJiraCredentialVersion"})
        self.assertNotIn("RBI_STAGING_ACCOUNTS_JSON", [secret["Name"] for secret in worker["ContainerDefinitions"][0]["Secrets"]])

    def test_task_permissions_and_egress_are_staging_scoped(self):
        for security_group in ("AlbSecurityGroup", "ServiceSecurityGroup", "DatabaseSecurityGroup", "EndpointSecurityGroup"):
            egress = self.resources[security_group]["Properties"]["SecurityGroupEgress"]
            self.assertNotIn("0.0.0.0/0", [rule.get("CidrIp") for rule in egress])
        policy = self.resources["EcsTaskRole"]["Properties"]["Policies"][0]["PolicyDocument"]
        statements = policy["Statement"]
        self.assertEqual(len(statements), 3)
        for statement in statements:
            self.assertNotEqual(statement.get("Resource"), "*")
        self.assertIn("StagingBucket", json.dumps(statements))
        self.assertIn("StagingQueue", json.dumps(statements))
        self.assertIn("StagingKey", json.dumps(statements))
        self.assertNotIn("s3:DeleteObject", json.dumps(statements))

    def test_runbook_requires_preview_and_documents_safe_probes(self):
        runbook = (ROOT / "deployment" / "staging" / "RUNBOOK.md").read_text(encoding="utf-8")
        for expected in (
            "ap-south-1",
            "--no-execute-changeset",
            "python3 -m deployment.staging.validate",
            "StagingDeploymentApproval=approved",
            "health/live",
            "health/ready",
            "Cross-environment reads and writes are denied",
            "delete-stack",
            "never record credentials",
            "RBI_ARTIFACT_BUCKET",
            "RBI_ARTIFACT_KMS_KEY_ID",
            "RBI_RETENTION_POLICY_JSON",
            "--dry-run",
            "--force-new-deployment",
            "describe-secret",
            "secure-secret-revoke-version",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected.lower(), runbook.lower())

    def test_template_has_no_secret_values_or_live_jira_enablement(self):
        serialized = json.dumps(self.template)
        self.assertIn('"Jira": "disabled"', serialized)
        self.assertNotIn("RBI_JIRA_API_TOKEN", serialized)
        self.assertNotIn("RBI_JIRA_ENABLED=1", serialized)
        self.assertNotIn("customer", serialized.lower())

    def test_offline_manifest_preflight_accepts_the_reviewed_template(self):
        self.assertEqual(validate_manifest(), self.template)

    def test_offline_manifest_preflight_rejects_malformed_resources_safely(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "bad.json"
            malformed = copy.deepcopy(self.template)
            del malformed["Resources"]["ApplicationLoadBalancer"]
            path.write_text(json.dumps(malformed), encoding="utf-8")
            with self.assertRaises(StagingConfigurationError) as error:
                validate_manifest(path)
            self.assertEqual(error.exception.code, "STAGING_MANIFEST_RESOURCES_INCOMPLETE")

    def test_offline_manifest_preflight_rejects_task_jira_enablement(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "jira.json"
            unsafe = copy.deepcopy(self.template)
            unsafe["Resources"]["WebTaskDefinition"]["Properties"]["ContainerDefinitions"][0]["Environment"].append(
                {"Name": "RBI_JIRA_ENABLED", "Value": "1"}
            )
            path.write_text(json.dumps(unsafe), encoding="utf-8")
            with self.assertRaises(StagingConfigurationError) as error:
                validate_manifest(path)
            self.assertEqual(error.exception.code, "STAGING_LIVE_JIRA_ENABLED")

    def test_missing_or_cross_environment_configuration_fails_closed(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = root / "data"
            data_dir.mkdir()
            data_dir.chmod(0o700)
            accounts = root / "accounts.json"
            accounts.write_text(
                '[{"name":"analyst","role":"analyst","password":"safe-password-123","entities":null}]',
                encoding="utf-8",
            )
            accounts.chmod(0o600)
            valid = {
                "RBI_DATA_DIR": str(data_dir),
                "RBI_ACCOUNTS_FILE": str(accounts),
                "RBI_ENVIRONMENT": "staging",
                "RBI_SECRET_NAMESPACE": "staging",
                "RBI_SECRET_CONTRACT_VERSION": "1",
                "RBI_SECRET_ROTATION_MODE": "force-new-deployment",
                "RBI_STAGING_ACCOUNT_ID": "111122223333",
                "RBI_PRODUCTION_ACCOUNT_ID": "444455556666",
                "RBI_STAGING_ORIGIN": "https://staging.example.test",
                "RBI_PRODUCTION_ORIGIN": "https://app.example.test",
                "RBI_STAGING_ACCOUNTS_SECRET_ARN": "arn:aws:secretsmanager:ap-south-1:111122223333:secret:staging-accounts",
                "RBI_STAGING_DATABASE_SECRET_ARN": "arn:aws:secretsmanager:ap-south-1:111122223333:secret:staging-db",
                "RBI_STAGING_OIDC_SECRET_ARN": "arn:aws:secretsmanager:ap-south-1:111122223333:secret:staging-oidc",
                "RBI_STAGING_DEPLOY_APPROVAL": "approved",
            }
            environment = from_env(valid)
            self.assertEqual(environment.staging_account_id, "111122223333")
            for invalid in (
                dict(valid, RBI_ENVIRONMENT="production"),
                dict(valid, RBI_STAGING_ACCOUNT_ID="444455556666"),
                dict(valid, RBI_STAGING_ORIGIN=valid["RBI_PRODUCTION_ORIGIN"]),
                dict(valid, RBI_STAGING_ORIGIN="https://APP.EXAMPLE.TEST:443"),
                dict(valid, RBI_STAGING_DEPLOY_APPROVAL="pending"),
                dict(valid, RBI_SECRET_NAMESPACE="production"),
                dict(valid, RBI_STAGING_DATABASE_SECRET_ARN="arn:aws:secretsmanager:us-east-1:111122223333:secret:staging-db"),
                dict(valid, RBI_STAGING_OIDC_SECRET_ARN="arn:aws:secretsmanager:ap-south-1:444455556666:secret:staging-oidc"),
                dict(valid, RBI_STAGING_ACCOUNTS_SECRET_ARN="arn:aws:secretsmanager:ap-south-1:111122223333:secret:production-accounts"),
            ):
                with self.subTest(invalid=invalid), self.assertRaises(StagingConfigurationError) as error:
                    from_env(invalid)
                self.assertNotIn("safe-password-123", str(error.exception))

    def test_staging_entrypoint_materializes_accounts_with_private_permissions(self):
        with TemporaryDirectory() as temp:
            data_dir = Path(temp) / "data"
            environment = {
                "RBI_DATA_DIR": str(data_dir),
                "RBI_ENVIRONMENT": "staging",
                "RBI_SECRET_NAMESPACE": "staging",
                "RBI_SECRET_CONTRACT_VERSION": "1",
                "RBI_SECRET_ROTATION_MODE": "force-new-deployment",
                "RBI_STAGING_ACCOUNTS_JSON": json.dumps([
                    {"name": "analyst", "role": "analyst", "password": "safe-password-123", "entities": None}
                ]),
                "RBI_STAGING_OIDC_SECRET_ARN": json.dumps({
                    "issuer": "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_example",
                    "audience": "staging-client",
                    "revocation_file": str(Path(temp) / "data" / "revoked-identities.json"),
                }),
            }
            path = prepare_environment(environment)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(environment["RBI_ACCOUNTS_FILE"], str(path))
            self.assertNotIn("RBI_STAGING_ACCOUNTS_JSON", environment)
            with self.assertRaises(SystemExit) as error:
                prepare_environment({"RBI_DATA_DIR": str(data_dir), "RBI_STAGING_ACCOUNTS_JSON": "not-json"})
            self.assertIn("STAGING_ACCOUNTS_INVALID", str(error.exception))
            self.assertNotIn("not-json", str(error.exception))

    def test_staging_entrypoint_materializes_oidc_config_without_retaining_secret(self):
        with TemporaryDirectory() as temp:
            data_dir = Path(temp) / "data"
            environment = {
                "RBI_DATA_DIR": str(data_dir),
                "RBI_ENVIRONMENT": "staging",
                "RBI_SECRET_NAMESPACE": "staging",
                "RBI_SECRET_CONTRACT_VERSION": "1",
                "RBI_SECRET_ROTATION_MODE": "force-new-deployment",
                "RBI_STAGING_ACCOUNTS_JSON": json.dumps([
                    {"name": "analyst", "role": "analyst", "password": "safe-password-123", "entities": None}
                ]),
                "RBI_STAGING_OIDC_SECRET_ARN": json.dumps({
                    "issuer": "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_example",
                    "audience": "staging-client",
                    "revocation_file": str(data_dir / "revoked-identities.json"),
                }),
            }
            path = prepare_environment(environment)
            self.addCleanup(path.unlink, missing_ok=True)
            self.assertEqual(environment["RBI_AUTH_MODE"], "oidc")
            self.assertEqual(environment["RBI_OIDC_PROVIDER"], "cognito")
            self.assertNotIn("RBI_STAGING_OIDC_SECRET_ARN", environment)

    def test_staging_entrypoint_prepares_before_starting_the_requested_command(self):
        with TemporaryDirectory() as temp:
            environment = {
                "RBI_DATA_DIR": str(Path(temp) / "data"),
                "RBI_ENVIRONMENT": "staging",
                "RBI_SECRET_NAMESPACE": "staging",
                "RBI_SECRET_CONTRACT_VERSION": "1",
                "RBI_SECRET_ROTATION_MODE": "force-new-deployment",
                "RBI_STAGING_ACCOUNTS_JSON": json.dumps([
                    {"name": "analyst", "role": "analyst", "password": "safe-password-123", "entities": None}
                ]),
                "RBI_STAGING_OIDC_SECRET_ARN": json.dumps({
                    "issuer": "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_example",
                    "audience": "staging-client",
                    "revocation_file": str(Path(temp) / "data" / "revoked-identities.json"),
                }),
            }
            with patch.dict("os.environ", environment, clear=False), patch("circular_app.staging_entrypoint.subprocess.Popen") as popen:
                process = popen.return_value
                process.wait.return_value = 0
                self.assertEqual(main(["gunicorn", "circular_app.wsgi:app"]), 0)
                popen.assert_called_once_with(["gunicorn", "circular_app.wsgi:app"])
                process.wait.assert_called_once_with()
                account_path = Path(os.environ["RBI_ACCOUNTS_FILE"])
            self.assertFalse(account_path.exists())

    def test_manifest_rejects_wildcard_cross_environment_and_mismatched_task_secret_bindings(self):
        mutations = []
        wildcard = copy.deepcopy(self.template)
        wildcard["Resources"]["EcsExecutionRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0]["Resource"] = "*"
        mutations.append(wildcard)
        cross_environment = copy.deepcopy(self.template)
        cross_environment["Resources"]["EcsExecutionRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0]["Resource"][0] = {"Ref": "ProductionSecretArn"}
        mutations.append(cross_environment)
        mismatched_task = copy.deepcopy(self.template)
        mismatched_task["Resources"]["WebTaskDefinition"]["Properties"]["ContainerDefinitions"][0]["Secrets"][0]["ValueFrom"] = {"Ref": "ProductionSecretArn"}
        mutations.append(mismatched_task)
        wildcard_kms = copy.deepcopy(self.template)
        wildcard_kms["Resources"]["EcsExecutionRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][1]["Resource"] = "*"
        mutations.append(wildcard_kms)
        for index, mutated in enumerate(mutations):
            with self.subTest(index=index), TemporaryDirectory() as temp:
                path = Path(temp) / "mutated.json"
                path.write_text(json.dumps(mutated), encoding="utf-8")
                with self.assertRaises(StagingConfigurationError) as error:
                    validate_manifest(path)
                self.assertIn("SECRET", error.exception.code)

    def test_staging_entrypoint_rejects_wrong_environment_contract(self):
        with TemporaryDirectory() as temp:
            environment = {
                "RBI_ENVIRONMENT": "staging",
                "RBI_SECRET_NAMESPACE": "production",
                "RBI_SECRET_CONTRACT_VERSION": "1",
                "RBI_SECRET_ROTATION_MODE": "force-new-deployment",
                "RBI_DATA_DIR": str(Path(temp) / "data"),
                "RBI_STAGING_ACCOUNTS_JSON": "[]",
            }
            with self.assertRaises(SystemExit) as error:
                prepare_environment(environment)
            self.assertIn("STAGING_SECRET_CONTRACT_INVALID", str(error.exception))


if __name__ == "__main__":
    unittest.main()
