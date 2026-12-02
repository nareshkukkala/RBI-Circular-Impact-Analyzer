"""Story 5.2: immutable Jira mapping revisions and safe approved-batch previews."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from circular_app.authorization import AuthorizationContext, AuthorizationDenied
from circular_app.delivery import (
    JiraClient,
    JiraConfig,
    JiraFieldMetadataResult,
    JiraIntegrationService,
    JiraDispatchService,
    JiraIntegrationError,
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


class DispatchClient:
    outcomes = []

    def __init__(self, _config=None):
        self.calls = []

    def create_payload(self, payload, marker):
        self.calls.append((payload, marker))
        return self.outcomes.pop(0)


class ReconcileClient:
    def __init__(self, outcome):
        self.config = JiraConfig("https://sandbox.atlassian.net", "operator@example.test", "fixture-secret", "PROJ", "Story")
        self.outcome = outcome
        self.lookups = []

    def lookup(self, marker):
        self.lookups.append(marker)
        return self.outcome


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
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("created", key="PROJ-9")]
        JiraDispatchService(self.store).dispatch_story(
            1, 2, "1-1", preview["snapshot_id"], context=self.context,
            client=DispatchClient(), idempotency_key="transfer-dispatch", request_id="transfer-dispatch",
        )
        transfer = Path(self.directory.name) / "transfer.json"
        export_sqlite(Path(self.directory.name) / "workspace.sqlite3", transfer, workspace_key="workspace-a")
        target = Store(Path(self.directory.name) / "target.sqlite3")
        import_snapshot(transfer, target.connect, "sqlite", target.artifact_store)
        with target.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_mapping_revision").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT snapshot_id FROM jira_preview_snapshot").fetchone()[0], preview["snapshot_id"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_creation_intent").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_dispatch_outcome WHERE status = 'succeeded'").fetchone()[0], 1)

    def test_unauthorized_and_cross_workspace_requests_fail_closed(self):
        with self.assertRaises(AuthorizationDenied):
            self.service.preview(1, 2, context=AuthorizationContext("local:analyst", "local", "workspace-a", "analyst"))
        with self.assertRaises(AuthorizationDenied):
            self.service.snapshot("jprev_" + "0" * 32,
                                  context=AuthorizationContext("local:product", "local", "workspace-b", "product"))

    def test_dispatch_claims_before_write_and_reuses_success(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-preview")
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("created", key="PROJ-7")]
        client = DispatchClient()
        dispatcher = JiraDispatchService(self.store, self.env)
        result = dispatcher.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                            client=client, idempotency_key="dispatch-1", request_id="dispatch-1")
        repeated = dispatcher.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                             client=client, idempotency_key="dispatch-2", request_id="dispatch-2")
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(repeated["status"], "succeeded")
        self.assertTrue(repeated["reused"])
        self.assertEqual(len(client.calls), 1)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_creation_intent").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_dispatch_attempt").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_dispatch_audit").fetchone()[0], 2)
            with self.assertRaises(Exception):
                db.execute("UPDATE jira_creation_intent SET marker = 'rbi-' || printf('%032d', 0) WHERE intent_id = ?", (result["intent_id"],))
            with self.assertRaises(Exception):
                db.execute("DELETE FROM jira_dispatch_audit WHERE intent_id = ?", (result["intent_id"],))

        second_preview = self.service.preview(1, 2, context=self.context, request_id="req-preview-duplicate")
        with self.assertRaisesRegex(JiraIntegrationError, "idempotency"):
            dispatcher.dispatch_story(1, 2, "1-1", second_preview["snapshot_id"], context=self.context,
                                       client=client, idempotency_key="dispatch-1", request_id="dispatch-conflict")

    def test_dispatch_serializes_in_flight_attempts(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-in-flight")
        dispatcher = JiraDispatchService(self.store, self.env)
        with self.store.connect() as db:
            state = dispatcher._state(db, preview["snapshot_id"], 1, 2, "1-1", self.context)
        state["context"] = self.context
        claim = dispatcher._claim(state, preview["snapshot_id"], "in-flight", "in-flight", self.context.identity_ref)
        self.assertTrue(claim["claimed"])
        client = DispatchClient()
        result = dispatcher.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                            client=client, idempotency_key="in-flight-second", request_id="in-flight-second")
        self.assertEqual(result["status"], "in_progress")
        self.assertTrue(result["reused"])
        self.assertEqual(client.calls, [])
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_dispatch_attempt").fetchone()[0], 1)

    def test_dispatch_serializes_a_real_concurrent_claim(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-race")
        from circular_app.delivery import JiraOutcome

        class BlockingClient:
            def __init__(self):
                self.calls = 0
                self.started = threading.Event()
                self.release = threading.Event()

            def create_payload(self, _payload, _marker):
                self.calls += 1
                self.started.set()
                self.release.wait(2)
                return JiraOutcome("created", key="PROJ-12")

        client = BlockingClient()
        dispatcher = JiraDispatchService(self.store, self.env)
        results = {}

        def dispatch(key):
            results[key] = dispatcher.dispatch_story(
                1, 2, "1-1", preview["snapshot_id"], context=self.context, client=client,
                idempotency_key=key, request_id=key,
            )

        first = threading.Thread(target=dispatch, args=("race-one",))
        first.start()
        self.assertTrue(client.started.wait(2))
        second = threading.Thread(target=dispatch, args=("race-two",))
        second.start()
        second.join(2)
        client.release.set()
        first.join(2)
        self.assertEqual(client.calls, 1)
        self.assertEqual(results["race-one"]["status"], "succeeded")
        self.assertEqual(results["race-two"]["status"], "in_progress")

    def test_dispatch_batch_preserves_partial_success_and_retries_only_failure(self):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT payload FROM assessment_revision WHERE workspace_key = ? AND assessment = 1 AND revision = 2",
                (self.store.workspace_key,),
            ).fetchone()
            data = json.loads(row["payload"])
            data["compliance"]["revision"] = 3
            data["product_approval"]["revision"] = 3
            data["stories"].append({
                "id": "1-2", "title": "Second story", "description": "Description",
                "acceptance_criteria": "Criteria", "owner": "Payments", "gap_id": "2",
                "source_url": "/sources/1", "scope": "payments",
            })
            Workflow.insert(db, 1, 3, data, "Dev", "product", self.store.workspace_key)
        preview = self.service.preview(1, 3, context=self.context, request_id="req-partial")
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("created", key="PROJ-10"), JiraOutcome("failed")]
        client = DispatchClient()
        dispatcher = JiraDispatchService(self.store, self.env)
        first = dispatcher.dispatch_batch(1, 3, preview["snapshot_id"], data["stories"], context=self.context,
                                           client=client, idempotency_key="partial-batch", request_id="partial-batch")
        self.assertEqual(first["1-1"]["status"], "succeeded")
        self.assertEqual(first["1-2"]["status"], "failed")
        DispatchClient.outcomes = [JiraOutcome("created", key="PROJ-11")]
        second = dispatcher.dispatch_batch(1, 3, preview["snapshot_id"], data["stories"], context=self.context,
                                            client=client, idempotency_key="partial-batch-retry", request_id="partial-retry")
        self.assertEqual(second["1-1"]["status"], "succeeded")
        self.assertTrue(second["1-1"]["reused"])
        self.assertEqual(second["1-2"]["status"], "succeeded")
        self.assertEqual(len(client.calls), 3)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_dispatch_attempt").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_dispatch_outcome WHERE status = 'uncertain'").fetchone()[0], 0)

    def test_dispatch_holds_uncertain_and_rejects_stale_preview_without_write(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-preview")
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("uncertain"), JiraOutcome("created", key="PROJ-8")]
        client = DispatchClient()
        dispatcher = JiraDispatchService(self.store, self.env)
        first = dispatcher.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                           client=client, idempotency_key="dispatch-u1", request_id="dispatch-u1")
        held = dispatcher.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                         client=client, idempotency_key="dispatch-u2", request_id="dispatch-u2")
        self.assertEqual(first["status"], "uncertain")
        self.assertEqual(held["status"], "uncertain")
        self.assertEqual(len(client.calls), 1)
        self.service.save_mapping({"customfield_123": "title"}, context=self.context, request_id="mapping-change")
        with self.assertRaisesRegex(JiraIntegrationError, "stale"):
            dispatcher.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                       client=client, idempotency_key="dispatch-stale", request_id="dispatch-stale")
        self.assertEqual(len(client.calls), 1)

    def test_reconcile_unique_match_is_lookup_only_and_idempotent(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-preview")
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("uncertain")]
        create_client = DispatchClient()
        dispatch = JiraDispatchService(self.store, self.env)
        first = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                        client=create_client, idempotency_key="reconcile-uncertain",
                                        request_id="reconcile-uncertain")
        self.assertEqual(first["status"], "uncertain")
        before = dispatch.RECONCILIATION_AGE_SECONDS
        dispatch.RECONCILIATION_AGE_SECONDS = 0
        try:
            lookup_client = ReconcileClient(JiraOutcome("created", key="PROJ-44"))
            result = dispatch.reconcile_intent(
                first["intent_id"], context=self.context, client=lookup_client, request_id="reconcile-1",
            )
            repeated = dispatch.reconcile_intent(
                first["intent_id"], context=self.context, client=lookup_client, request_id="reconcile-1",
            )
        finally:
            dispatch.RECONCILIATION_AGE_SECONDS = before
        self.assertEqual(result["resolution"], "confirmed_success")
        self.assertEqual(result["issue_key"], "PROJ-44")
        self.assertTrue(repeated["reused"])
        self.assertEqual(len(lookup_client.lookups), 1)
        self.assertEqual(len(create_client.calls), 1)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_reconciliation_evidence").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT evidence_code FROM jira_reconciliation_evidence").fetchone()[0], "unique_match")
        transfer = Path(self.directory.name) / "reconcile-transfer.json"
        export_sqlite(Path(self.directory.name) / "workspace.sqlite3", transfer, workspace_key="workspace-a")
        target = Store(Path(self.directory.name) / "reconcile-target.sqlite3")
        import_snapshot(transfer, target.connect, "sqlite", target.artifact_store)
        with target.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_reconciliation_evidence").fetchone()[0], 1)
        replay = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                         client=create_client, idempotency_key="reconcile-replay",
                                         request_id="reconcile-replay")
        self.assertEqual(replay["status"], "succeeded")
        self.assertEqual(len(create_client.calls), 1)

    def test_reconcile_inconclusive_evidence_keeps_intent_held(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-held")
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("uncertain")]
        create_client = DispatchClient()
        dispatch = JiraDispatchService(self.store, self.env)
        first = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                        client=create_client, idempotency_key="reconcile-held",
                                        request_id="reconcile-held")
        before = dispatch.RECONCILIATION_AGE_SECONDS
        dispatch.RECONCILIATION_AGE_SECONDS = 0
        try:
            result = dispatch.reconcile_intent(
                first["intent_id"], context=self.context,
                client=ReconcileClient(JiraOutcome("not_found", code="no_unique_match")),
                request_id="reconcile-held-1",
            )
        finally:
            dispatch.RECONCILIATION_AGE_SECONDS = before
        self.assertEqual(result["resolution"], "still_uncertain")
        self.assertEqual(result["evidence_code"], "no_unique_match")
        retry = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                        client=create_client, idempotency_key="reconcile-held-retry",
                                        request_id="reconcile-held-retry")
        self.assertEqual(retry["status"], "uncertain")
        self.assertEqual(len(create_client.calls), 1)

    def test_reconcile_provider_rejection_is_confirmed_failure(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-failure")
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("failed")]
        dispatch = JiraDispatchService(self.store, self.env)
        first = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                        client=DispatchClient(), idempotency_key="reconcile-failure",
                                        request_id="reconcile-failure")
        result = dispatch.reconcile_intent(
            first["intent_id"], context=self.context,
            client=ReconcileClient(JiraOutcome("created", key="PROJ-99")), request_id="reconcile-failure-1",
        )
        self.assertEqual(result["resolution"], "confirmed_failure")
        self.assertEqual(result["evidence_code"], "provider_rejected")

    def test_reconcile_changed_pins_stays_held_without_lookup(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-stale")
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("uncertain")]
        dispatch = JiraDispatchService(self.store, self.env)
        first = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                        client=DispatchClient(), idempotency_key="reconcile-stale",
                                        request_id="reconcile-stale")
        self.service.save_mapping({"customfield_123": "title"}, context=self.context, request_id="reconcile-stale-mapping")
        before = dispatch.RECONCILIATION_AGE_SECONDS
        dispatch.RECONCILIATION_AGE_SECONDS = 0
        lookup_client = ReconcileClient(JiraOutcome("created", key="PROJ-101"))
        try:
            result = dispatch.reconcile_intent(
                first["intent_id"], context=self.context, client=lookup_client, request_id="reconcile-stale-1",
            )
        finally:
            dispatch.RECONCILIATION_AGE_SECONDS = before
        self.assertEqual(result["evidence_code"], "mapping_changed")
        self.assertEqual(result["resolution"], "still_uncertain")
        self.assertEqual(lookup_client.lookups, [])

    def test_reconcile_operator_hold_is_auditable_and_immutable(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-decision")
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("uncertain")]
        dispatch = JiraDispatchService(self.store, self.env)
        first = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                        client=DispatchClient(), idempotency_key="reconcile-decision",
                                        request_id="reconcile-decision")
        result = dispatch.reconcile_intent(
            first["intent_id"], context=self.context, request_id="reconcile-decision-1",
            decision="hold", rationale="Provider evidence is still inconclusive.",
        )
        repeated = dispatch.reconcile_intent(
            first["intent_id"], context=self.context, request_id="reconcile-decision-1",
            decision="hold", rationale="Provider evidence is still inconclusive.",
        )
        self.assertEqual(result["decision"], "hold")
        self.assertTrue(repeated["reused"])
        with self.assertRaisesRegex(JiraIntegrationError, "identity"):
            dispatch.reconcile_intent(
                first["intent_id"], context=self.context, request_id="reconcile-decision-1",
                decision="abandon", rationale="Conflicting instruction.",
            )
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_reconciliation_decision").fetchone()[0], 1)
            with self.assertRaises(Exception):
                db.execute("UPDATE jira_reconciliation_decision SET rationale = 'changed'")

    def test_reconcile_is_product_only_and_workspace_scoped(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-auth")
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("uncertain")]
        dispatch = JiraDispatchService(self.store, self.env)
        first = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                        client=DispatchClient(), idempotency_key="reconcile-auth",
                                        request_id="reconcile-auth")
        lookup = ReconcileClient(JiraOutcome("created", key="PROJ-77"))
        with self.assertRaises(AuthorizationDenied):
            dispatch.reconcile_intent(
                first["intent_id"], context=AuthorizationContext("local:analyst", "local", "workspace-a", "analyst"),
                client=lookup, request_id="reconcile-auth-analyst",
            )
        with self.assertRaises(AuthorizationDenied):
            dispatch.reconcile_intent(
                first["intent_id"], context=AuthorizationContext("local:other", "local", "workspace-b", "product"),
                client=lookup, request_id="reconcile-auth-other",
            )
        self.assertEqual(lookup.lookups, [])

    def test_abandon_allows_a_new_target_intent_before_explicit_dispatch(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-retarget-old")
        from circular_app.delivery import JiraOutcome
        DispatchClient.outcomes = [JiraOutcome("uncertain")]
        dispatch = JiraDispatchService(self.store, self.env)
        first = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                        client=DispatchClient(), idempotency_key="reconcile-retarget-old",
                                        request_id="reconcile-retarget-old")
        abandoned = dispatch.reconcile_intent(
            first["intent_id"], context=self.context, request_id="reconcile-abandon",
            decision="abandon", rationale="The original Jira target was retired.",
        )
        self.assertEqual(abandoned["decision"], "abandon")
        integration = JiraIntegrationService(self.store, self.env, ValidTargetClient)
        integration.save("https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref",
                         context=self.context, request_id="retarget-save")
        integration.validate(context=self.context, request_id="retarget-validate")
        integration.enable(context=self.context, request_id="retarget-enable")
        new_preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-retarget-new")
        DispatchClient.outcomes = [JiraOutcome("created", key="PROJ-78")]
        result = dispatch.dispatch_story(1, 2, "1-1", new_preview["snapshot_id"], context=self.context,
                                         client=DispatchClient(), idempotency_key="reconcile-retarget-new",
                                         request_id="reconcile-retarget-new")
        self.assertEqual(result["status"], "succeeded")
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_creation_intent").fetchone()[0], 2)

    def test_reconcile_target_pin_drift_stays_held_without_lookup(self):
        from circular_app.delivery import JiraOutcome
        preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-target-drift")
        DispatchClient.outcomes = [JiraOutcome("uncertain")]
        dispatch = JiraDispatchService(self.store, self.env)
        first = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                        client=DispatchClient(), idempotency_key="reconcile-target-drift",
                                        request_id="reconcile-target-drift")
        JiraIntegrationService(self.store, self.env, ValidTargetClient).save(
            "https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref",
            context=self.context, request_id="reconcile-target-save")
        dispatch.RECONCILIATION_AGE_SECONDS = 0
        lookup = ReconcileClient(JiraOutcome("created", key="PROJ-102"))
        try:
            result = dispatch.reconcile_intent(
                first["intent_id"], context=self.context, client=lookup,
                request_id="reconcile-target-result",
            )
        finally:
            dispatch.RECONCILIATION_AGE_SECONDS = 15 * 60
        self.assertEqual(result["evidence_code"], "target_changed")
        self.assertEqual(lookup.lookups, [])

    def test_reconcile_assessment_pin_drift_stays_held_without_lookup(self):
        from circular_app.delivery import JiraOutcome
        preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-assessment-drift")
        DispatchClient.outcomes = [JiraOutcome("uncertain")]
        dispatch = JiraDispatchService(self.store, self.env)
        first = dispatch.dispatch_story(1, 2, "1-1", preview["snapshot_id"], context=self.context,
                                        client=DispatchClient(), idempotency_key="reconcile-assessment-drift",
                                        request_id="reconcile-assessment-drift")
        with self.store.connect() as db:
            row = db.execute(
                "SELECT payload FROM assessment_revision WHERE workspace_key = ? AND assessment = 1 AND revision = 2",
                (self.store.workspace_key,),
            ).fetchone()
            Workflow.insert(db, 1, 3, json.loads(row["payload"]), "Dev", "assessment changed", self.store.workspace_key)
        dispatch.RECONCILIATION_AGE_SECONDS = 0
        lookup = ReconcileClient(JiraOutcome("created", key="PROJ-103"))
        try:
            result = dispatch.reconcile_intent(
                first["intent_id"], context=self.context, client=lookup,
                request_id="reconcile-assessment-result",
            )
        finally:
            dispatch.RECONCILIATION_AGE_SECONDS = 15 * 60
        self.assertEqual(result["evidence_code"], "assessment_changed")
        self.assertEqual(lookup.lookups, [])

    def test_reconcile_young_claim_is_not_looked_up(self):
        preview = self.service.preview(1, 2, context=self.context, request_id="req-reconcile-young")
        dispatcher = JiraDispatchService(self.store, self.env)
        with self.store.connect() as db:
            state = dispatcher._state(db, preview["snapshot_id"], 1, 2, "1-1", self.context)
        state["context"] = self.context
        claim = dispatcher._claim(state, preview["snapshot_id"], "reconcile-young", "reconcile-young", self.context.identity_ref)
        result = dispatcher.reconcile_intent(
            claim["intent"]["intent_id"], context=self.context,
            client=ReconcileClient(__import__("circular_app.delivery", fromlist=["JiraOutcome"]).JiraOutcome("created", key="PROJ-55")),
            request_id="reconcile-young-1",
        )
        self.assertEqual(result["resolution"], "reconciliation_not_yet_due")
        self.assertEqual(result["evidence_code"], "claim_younger_than_15_minutes")


if __name__ == "__main__":
    unittest.main()
