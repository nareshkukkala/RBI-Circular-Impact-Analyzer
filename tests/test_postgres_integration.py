"""Optional live PostgreSQL contract tests used by CI and staging validation."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.artifacts import LocalArtifactStore
from circular_app.authorization import AuthorizationContext
from circular_app.delivery import JiraIntegrationService
from circular_app.memberships import MembershipStore
from circular_app.pilot import Pilot
from circular_app.sources import Store
from circular_app.workflow import Workflow
from circular_app.database import PostgresStore


class PostgreSQLIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ.get("RBI_TEST_POSTGRES_URL")
        if not cls.url:
            raise unittest.SkipTest("RBI_TEST_POSTGRES_URL is not configured")

    def test_migrate_transfer_and_use_transactional_workspace(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            sqlite_path = root / "source.sqlite3"
            sqlite_store = Store(sqlite_path)
            source_id, _ = sqlite_store.save(
                "https://rbi.org.in/a", "https://rbi.org.in/a", "RBI", "text/html",
                b"<html><body>RBI circular evidence words for a deterministic integration fixture.</body></html>",
            )
            Workflow(sqlite_store)
            Pilot(sqlite_store).record(
                {"benchmark": "b", "segment": "s", "metric": "completion", "numerator": "1", "denominator": "1"},
                "product",
            )
            sqlite_path.chmod(0o600)
            snapshot = root / "transfer.json"
            export_sqlite(sqlite_path, snapshot)

            postgres = PostgresStore(self.url, artifact_store=LocalArtifactStore(root / "postgres-objects"))
            import_snapshot(snapshot, postgres.connect, "postgres", postgres.artifact_store)
            self.assertTrue(postgres.schema_ready())
            self.assertEqual(postgres.get(source_id)["digest"], sqlite_store.get(source_id)["digest"])

            new_source_id, _ = postgres.save(
                "https://rbi.org.in/b", "https://rbi.org.in/b", "RBI", "text/html",
                b"<html><body>Second circular evidence words for a deterministic integration fixture.</body></html>",
            )
            self.assertGreater(new_source_id, source_id)
            new_observation_id = Pilot(postgres).record(
                {"benchmark": "b2", "segment": "s", "metric": "completion", "numerator": "1", "denominator": "1"},
                "product",
            )
            self.assertGreater(new_observation_id, 1)
            workflow = Workflow(postgres)
            assessment_id = workflow.create(new_source_id, {
                "entity": "bank", "product": "upi", "owner": "compliance",
                "classification": "medium", "baseline": "baseline",
            }, "analyst")
            self.assertEqual(workflow.history(assessment_id)[0]["assessment"], assessment_id)
            memberships = MembershipStore(postgres)
            membership = memberships.add(
                "pg-user", "https://issuer.example", "analyst", None,
                "oidc:operator", "PostgreSQL membership", "pg-add",
            )
            self.assertEqual(memberships.resolve(membership.identity_ref, membership.issuer).role, "analyst")
            membership = memberships.update(membership.id, "compliance", ["bank"], "oidc:operator", "Promoted", "pg-update")
            membership = memberships.deactivate(membership.id, "oidc:operator", "Paused", "pg-deactivate")
            self.assertIsNone(memberships.resolve(membership.identity_ref, membership.issuer))
            membership = memberships.reactivate(membership.id, "oidc:operator", "Restored", "pg-reactivate")
            self.assertEqual(memberships.resolve(membership.identity_ref, membership.issuer).role, "compliance")

            jira_env = {
                "RBI_JIRA_SANDBOX_ALLOWLIST": "https://sandbox.atlassian.net",
                "RBI_JIRA_SECRET_REFERENCE": "jira-secret-ref",
                "RBI_JIRA_CREDENTIALS_JSON": '{"email":"operator@example.test","api_token":"provider-only"}',
                "RBI_JIRA_CREDENTIAL_VERSION": "credential-v1",
            }
            jira_context = AuthorizationContext("local:product", "local", postgres.workspace_key, "product")
            jira = JiraIntegrationService(postgres, jira_env)
            saved = jira.save("https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref",
                              context=jira_context, request_id="pg-jira-save")
            self.assertEqual(saved["validation_state"], "unvalidated")
            self.assertEqual(jira.audit_history(context=jira_context)[0]["action"], "save")


if __name__ == "__main__":
    unittest.main()
