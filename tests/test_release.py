"""Release verification and rollback contract tests."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from scripts.verify_release import (
    ReleaseVerificationError,
    validate_rollback_pair,
    verify_ci_contract,
    verify_dependency_integrity,
    verify_security_contract,
    verify_staging_manifest,
)


ROOT = Path(__file__).parent.parent


class ReleaseVerificationTests(unittest.TestCase):
    def test_release_contracts_pass_without_provider_side_effects(self):
        verify_dependency_integrity()
        verify_security_contract()
        verify_ci_contract()
        verify_staging_manifest()

    def test_rollback_pair_requires_immutable_artifact_and_matching_parameters(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            parameter_file = root / "previous-parameters.json"
            parameter_bytes = b'{"ArtifactImageUri":"111122223333.dkr.ecr.ap-south-1.amazonaws.com/rbi@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","StagingAccountId":"111122223333","StagingDeploymentApproval":"approved"}'
            parameter_file.write_bytes(parameter_bytes)
            pair = {
                "artifact_image_uri": "111122223333.dkr.ecr.ap-south-1.amazonaws.com/rbi@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "configuration_digest": "sha256:" + hashlib.sha256(parameter_bytes).hexdigest(),
                "configuration_parameters_file": str(parameter_file),
                "release_commit": "a" * 40,
                "stack_name": "rbi-analyzer-staging",
                "region": "ap-south-1",
                "retained_resources": ["StagingBucket", "StagingDatabase", "StagingKey"],
                "execute": False,
                "probe_correlation_id": "rollback.20261201",
            }
            pair_file = root / "previous-pair.json"
            pair_file.write_text(json.dumps(pair), encoding="utf-8")
            self.assertEqual(validate_rollback_pair(pair_file), pair)

            unsafe = dict(pair, execute=True)
            pair_file.write_text(json.dumps(unsafe), encoding="utf-8")
            with self.assertRaises(ReleaseVerificationError) as error:
                validate_rollback_pair(pair_file)
            self.assertEqual(error.exception.code, "ROLLBACK_EXECUTION_NOT_ALLOWED")

            mismatch = dict(pair, artifact_image_uri="111122223333.dkr.ecr.ap-south-1.amazonaws.com/rbi@sha256:" + "b" * 64)
            pair_file.write_text(json.dumps(mismatch), encoding="utf-8")
            with self.assertRaises(ReleaseVerificationError) as error:
                validate_rollback_pair(pair_file)
            self.assertEqual(error.exception.code, "ROLLBACK_ARTIFACT_PAIR_MISMATCH")

            malformed = dict(pair, retained_resources=[None])
            pair_file.write_text(json.dumps(malformed), encoding="utf-8")
            with self.assertRaises(ReleaseVerificationError) as error:
                validate_rollback_pair(pair_file)
            self.assertEqual(error.exception.code, "ROLLBACK_DATA_RETENTION_INVALID")

            malformed = dict(pair, configuration_parameters_file=["not-a-path"])
            pair_file.write_text(json.dumps(malformed), encoding="utf-8")
            with self.assertRaises(ReleaseVerificationError) as error:
                validate_rollback_pair(pair_file)
            self.assertEqual(error.exception.code, "ROLLBACK_PARAMETERS_PATH_INVALID")

    def test_rollback_pair_rejects_repository_parameter_files(self):
        parameter_file = ROOT / "tests" / "test-release-parameters.json"
        pair = {
            "artifact_image_uri": "111122223333.dkr.ecr.ap-south-1.amazonaws.com/rbi@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "configuration_digest": "sha256:" + "a" * 64,
            "configuration_parameters_file": str(parameter_file),
            "release_commit": "a" * 40,
            "stack_name": "rbi-analyzer-staging",
            "region": "ap-south-1",
            "retained_resources": ["StagingBucket", "StagingDatabase", "StagingKey"],
            "execute": False,
            "probe_correlation_id": "rollback.20261201",
        }
        with TemporaryDirectory() as temp:
            pair_file = Path(temp) / "pair.json"
            pair_file.write_text(json.dumps(pair), encoding="utf-8")
            with self.assertRaises(ReleaseVerificationError) as error:
                validate_rollback_pair(pair_file)
            self.assertEqual(error.exception.code, "ROLLBACK_PARAMETERS_PATH_INVALID")

    def test_runbook_and_workflow_keep_provider_changes_manual(self):
        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        rollback = (ROOT / "deployment" / "staging" / "ROLLBACK.md").read_text(encoding="utf-8")
        self.assertIn("--no-execute-changeset", rollback)
        self.assertIn("set `execute` to `false`", rollback)
        self.assertIn("describe-change-set", rollback)
        self.assertIn("tests.test_workflow", rollback)
        self.assertNotIn("cloudformation execute-change-set", workflow)
        self.assertNotIn("docker push", workflow.lower())

    def test_release_cli_reports_only_safe_failure_codes(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "verify_release.py"), "--unsupported"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr.strip(), "RELEASE_VERIFY_FAILED code=USAGE")
        self.assertEqual(result.stdout, "")

    def test_local_recovery_contracts_run(self):
        result = subprocess.run(
            [sys.executable, "-m", "unittest", "tests.test_workflow", "tests.test_runtime"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
