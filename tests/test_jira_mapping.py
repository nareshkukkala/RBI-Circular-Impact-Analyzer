"""Story 5.2: immutable Jira mapping revisions and safe approved-batch previews."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from circular_app.authorization import AuthorizationContext, AuthorizationDenied
from circular_app.delivery import (
    JiraClient,
    JiraConfig,
    JiraFieldMetadataResult,
    JiraIntegrationService,
    JiraMappingService,
    JiraValidationResult,
    correlation_marker,
)
from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.sources import Store
from circular_app.workflow import Workflow


class ValidTargetClient:
    def __init__(self, config):
        self.config = config

    def validate_target(self):
        return JiraValidationResult(
            "valid", project_id="10001", project_key="PROJ", issue_type_id="10002",
            issue_type_name="Story", credential_version=self.config.credential_version,
            diagnostics=(), validated_at="2026-12-02T00:00:00Z",
        )


class PreviewClient:
    metadata_calls = 0
    preview_calls = 0

    def __init__(self, config):
        self.config = config

    def create_field_metadata(self):
        type(self).metadata_calls += 1
        return JiraFieldMetadataResult("valid", fields=(
            ("customfield_123", {"type": "string", "allowed_values": []}),
        ))

    def preview_diagnostics(self, story, marker, field_metadata):
        type(self).preview_calls += 1
        from circular_app.delivery import JiraClient
        return JiraClient(self.config).preview_diagnostics(story, marker, field_metadata)


class JiraMappingTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / "workspace.sqlite3", workspace_key="workspace-a")
        self.context = AuthorizationContext("local:product", "local", "workspace-a", "product")
        self.env = {
            "RBI_JIRA_SANDBOX_ALLOWLIST": "https://sandbox.atlassian.net",
            "RBI_JIRA_SECRET_REFERENCE": "jira-secret-ref",
            "RBI_JIRA_CREDENTIALS_JSON": json.dumps({"email": "operator@example.test", "api_token": "fixture-secret"}),
            "RBI_JIRA_CREDENTIAL_VERSION": "credential-v1",
            "RBI_JIRA_FIELD_MAPPING": json.dumps({"customfield_123": "owner"}),
        }
        integration = JiraIntegrationService(self.store, self.env, ValidTargetClient)
        integration.save("https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref", context=self.context)
        integration.validate(context=self.context)
        integration.enable(context=self.context)
        data = {
            "entity": "Payments", "product": "UPI",
            "compliance": {"actor": "Ravi", "revision": 2},
            "product_approval": {"actor": "Dev", "revision": 2},
            "stories": [{
                "id": "1-1", "title": "=Summary", "description": "<p>Line 1</p>\nLine 2",
                "acceptance_criteria": "Given the control\nThen verify it", "owner": "Payments",
                "gap_id": "1", "source_url": "/sources/1", "scope": "payments",
            }],
        }
        with self.store.connect() as db, db:
            Workflow.insert(db, 1, 2, data, "Dev", "product", self.store.workspace_key)
        PreviewClient.metadata_calls = 0
        PreviewClient.preview_calls = 0
        self.service = JiraMappingService(self.store, self.env, PreviewClient)

    def test_preview_is_exact_safe_batch_and_does_not_dispatch(self):
        from circular_app.delivery import JiraConfig
        config = JiraConfig("https://sandbox.atlassian.net", "operator@example.test", "fixture-secret", "PROJ", "Story")
        self.service.save_mapping({"customfield_123": "owner"}, context=self.context, request_id="req-save")
        applied = self.service.apply_mapping(config, context=self.context)
        self.assertEqual(dict(applied.field_mapping), {"customfield_123": "owner"})
        result = self.service.preview(1, 2, context=self.context, origin="https://workspace.example", request_id="req-1")
        self.assertTrue(result["eligible"])
        self.assertFalse(result["stale"])
        self.assertEqual(result["mapping_revision"], 1)
        payload = result["payload"][0]["payload"]["fields"]
        self.assertEqual(payload["customfield_123"], "Payments")
        self.assertEqual(payload["summary"], "'=Summary")
        self.assertNotIn("<p>", json.dumps(payload))
        self.assertEqual(payload["description"]["content"][0]["content"][0]["text"], "Line 1")
        self.assertEqual(PreviewClient.metadata_calls, 1)
        self.assertEqual(PreviewClient.preview_calls, 1)
        self.assertEqual(result["diagnostics"], [])

    def test_mapping_and_snapshot_are_immutable_and_mapping_change_stales_preview(self):
        result = self.service.preview(1, 2, context=self.context, request_id="req-2")
        snapshot = self.service.snapshot(result["snapshot_id"], context=self.context)
        self.assertEqual(snapshot["snapshot_id"], result["snapshot_id"])
        self.service.save_mapping({"customfield_123": "title"}, context=self.context, request_id="req-3")
        stale = self.service.snapshot(result["snapshot_id"], context=self.context)
        self.assertTrue(stale["stale"])
        self.assertIn("mapping_changed", stale["stale_codes"])
        with self.store.connect() as db:
            with self.assertRaises(Exception):
                db.execute("UPDATE jira_mapping_revision SET mapping = '{}' WHERE revision = 1")
            with self.assertRaises(Exception):
                db.execute("DELETE FROM jira_preview_snapshot WHERE snapshot_id = ?", (result["snapshot_id"],))

    def test_field_failures_are_typed_and_transfer_preserves_safe_evidence(self):
        config = JiraConfig(
            "https://sandbox.atlassian.net", "operator@example.test", "fixture-secret", "PROJ", "Story",
            required_fields=("summary", "description", "project", "issuetype", "labels", "customfield_123"),
            field_mapping=(("customfield_123", "owner"),),
        )
        story = {"id": "1-1", "title": "Title", "description": "Description", "acceptance_criteria": "Criteria", "owner": "x"}
        marker = correlation_marker("workspace-a", "PROJ", "1-1")
        _, unavailable = JiraClient(config).preview_diagnostics(story, marker, {})
        self.assertEqual(unavailable[0]["code"], "custom_field_unavailable")
        _, unsupported = JiraClient(config).preview_diagnostics(
            story, marker, {"customfield_123": {"type": "unsupported", "allowed_values": []}})
        self.assertEqual(unsupported[0]["code"], "unsupported_field_type")

        preview = self.service.preview(1, 2, context=self.context, request_id="req-transfer")
        transfer = Path(self.directory.name) / "transfer.json"
        export_sqlite(Path(self.directory.name) / "workspace.sqlite3", transfer, workspace_key="workspace-a")
        target = Store(Path(self.directory.name) / "target.sqlite3")
        import_snapshot(transfer, target.connect, "sqlite", target.artifact_store)
        with target.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_mapping_revision").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT snapshot_id FROM jira_preview_snapshot").fetchone()[0], preview["snapshot_id"])

    def test_unauthorized_and_cross_workspace_requests_fail_closed(self):
        with self.assertRaises(AuthorizationDenied):
            self.service.preview(1, 2, context=AuthorizationContext("local:analyst", "local", "workspace-a", "analyst"))
        with self.assertRaises(AuthorizationDenied):
            self.service.snapshot("jprev_" + "0" * 32,
                                  context=AuthorizationContext("local:product", "local", "workspace-b", "product"))


if __name__ == "__main__":
    unittest.main()
