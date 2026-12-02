"""Jira sandbox configuration, validation, isolation, and no-write guarantees."""

from io import BytesIO
from base64 import b64encode
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from circular_app.__main__ import application
from circular_app.access import Account
from circular_app.delivery import JiraClient, JiraConfig, JiraIntegrationError, JiraIntegrationService, JiraValidationResult
from circular_app.authorization import AuthorizationContext, AuthorizationDenied
from circular_app.backup import create_backup, restore_backup
from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.sources import Store


class Response(BytesIO):
    pass


class FakeOpener:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        return Response(json.dumps(next(self.answers)).encode())


class JiraIntegrationTests(unittest.TestCase):
    def context(self, workspace="workspace-a", entities=None):
        return AuthorizationContext("local:product", "local", workspace, "product", entities)

    def env(self, version="credential-v1"):
        return {
            "RBI_JIRA_SANDBOX_ALLOWLIST": "https://sandbox.atlassian.net",
            "RBI_JIRA_SECRET_REFERENCE": "jira-secret-ref",
            "RBI_JIRA_CREDENTIALS_JSON": json.dumps({"email": "operator@example.test", "api_token": "do-not-persist"}),
            "RBI_JIRA_CREDENTIAL_VERSION": version,
        }

    def test_validation_is_bounded_read_only_and_never_calls_issue_endpoint(self):
        config = JiraConfig("https://sandbox.atlassian.net", "operator@example.test", "do-not-persist", "PROJ", "Story",
                             credential_version="credential-v1")
        opener = FakeOpener(
            {"accountId": "account-1"},
            {"id": "10001", "key": "PROJ"},
            {"issueTypes": [{"id": "10002", "name": "Story"}]},
            {"permissions": {"CREATE_ISSUES": {"havePermission": True}, "BROWSE_PROJECTS": {"havePermission": True}}},
        )
        result = JiraClient(config, opener).validate_target()
        self.assertEqual(result.state, "valid")
        self.assertEqual(result.project_id, "10001")
        self.assertEqual(result.issue_type_id, "10002")
        self.assertTrue(all(request.get_method() == "GET" for request, _ in opener.requests))
        self.assertTrue(all(urlsplit(request.full_url).path != "/rest/api/3/issue" for request, _ in opener.requests))

    def test_revision_lifecycle_never_persists_provider_secret(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3", workspace_key="workspace-a")
            service = JiraIntegrationService(store, self.env())

            saved = service.save("https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref",
                                 context=self.context(), actor_ref="spoofed-actor", request_id="request-1")
            self.assertEqual(saved["validation_state"], "unvalidated")
            self.assertFalse(saved["enabled"])

            class ValidClient:
                def __init__(self, config):
                    self.config = config

                def validate_target(self):
                    from circular_app.delivery import JiraValidationResult
                    return JiraValidationResult(
                        "valid", project_id="10001", project_key="PROJ", issue_type_id="10002",
                        issue_type_name="Story", credential_version=self.config.credential_version,
                        diagnostics=({"code": "validated", "message": "safe"},), validated_at="2026-12-02T00:00:00Z",
                    )

            validated = JiraIntegrationService(store, self.env(), ValidClient).validate(
                context=self.context(), request_id="request-2")
            self.assertEqual(validated["validation_state"], "valid")
            enabled = JiraIntegrationService(store, self.env(), ValidClient).enable(
                context=self.context(), request_id="request-3")
            self.assertTrue(enabled["enabled"])
            with store.connect() as db:
                revisions = db.execute("SELECT * FROM jira_integration_revision ORDER BY revision").fetchall()
                audits = db.execute("SELECT action, outcome, actor_ref FROM jira_integration_audit ORDER BY id").fetchall()
            serialized = json.dumps([dict(row) for row in revisions])
            self.assertNotIn("do-not-persist", serialized)
            self.assertNotIn("operator@example.test", serialized)
            self.assertEqual([tuple(row) for row in audits],
                             [("save", "saved", "local:product"), ("validate", "validated", "local:product"),
                              ("enable", "enabled", "local:product")])

    def test_validation_follows_bounded_issue_type_pagination(self):
        config = JiraConfig("https://sandbox.atlassian.net", "operator@example.test", "do-not-persist", "PROJ", "Story",
                             credential_version="credential-v1")
        first_page = [{"id": str(index), "name": f"Type{index}"} for index in range(100)]
        opener = FakeOpener(
            {"accountId": "account-1"},
            {"id": "10001", "key": "PROJ"},
            {"issueTypes": first_page, "isLast": False},
            {"issueTypes": [{"id": "10002", "name": "Story"}], "isLast": True},
            {"permissions": {"CREATE_ISSUES": {"havePermission": True}, "BROWSE_PROJECTS": {"havePermission": True}}},
        )
        result = JiraClient(config, opener).validate_target()
        self.assertEqual(result.state, "valid")
        self.assertEqual(result.issue_type_id, "10002")
        self.assertEqual(urlsplit(opener.requests[2][0].full_url).query, "startAt=0&maxResults=100")
        self.assertEqual(urlsplit(opener.requests[3][0].full_url).query, "startAt=100&maxResults=100")

    def test_failed_validation_stays_disabled_and_stale_credentials_cannot_enable(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3", workspace_key="workspace-a")
            service = JiraIntegrationService(store, self.env(), lambda config: None)
            service.save("https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref", context=self.context())
            with self.assertRaises(JiraIntegrationError):
                JiraIntegrationService(store, {**self.env(), "RBI_JIRA_CREDENTIAL_VERSION": "credential-v2"}, lambda config: None).enable(context=self.context())
            self.assertFalse(service.current(context=self.context())["enabled"])

    def test_unapproved_target_records_safe_failed_revision_without_credentials(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3", workspace_key="workspace-a")
            service = JiraIntegrationService(store, {**self.env(), "RBI_JIRA_SANDBOX_ALLOWLIST": "https://other.atlassian.net"})
            service.save("https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref", context=self.context())
            failed = service.validate(context=self.context(), request_id="request-fail")
            self.assertEqual(failed["validation_state"], "failed")
            self.assertFalse(failed["enabled"])
            self.assertEqual(failed["diagnostics"][0]["code"], "target_not_approved")
            self.assertNotIn("do-not-persist", json.dumps(failed))

    def test_provider_permission_failure_stays_disabled_with_safe_diagnostics(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3", workspace_key="workspace-a")

            class PermissionDeniedClient:
                def __init__(self, config):
                    self.config = config

                def validate_target(self):
                    return JiraValidationResult(
                        "failed",
                        project_id="10001",
                        project_key="PROJ",
                        issue_type_id="10002",
                        issue_type_name="Story",
                        credential_version=self.config.credential_version,
                        diagnostics=({
                            "code": "permission_missing",
                            "message": "The Jira account lacks the required project permissions.",
                        },),
                    )

            service = JiraIntegrationService(store, self.env(), PermissionDeniedClient)
            service.save("https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref", context=self.context())
            failed = service.validate(context=self.context(), request_id="request-permission-fail")
            self.assertEqual(failed["validation_state"], "failed")
            self.assertFalse(failed["enabled"])
            self.assertEqual(failed["diagnostics"][0]["code"], "permission_missing")
            self.assertNotIn("do-not-persist", json.dumps(failed))

    def test_provider_factory_failure_becomes_safe_failed_revision(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3", workspace_key="workspace-a")

            def unavailable(_config):
                raise ConnectionError("provider details must not escape")

            service = JiraIntegrationService(store, self.env(), unavailable)
            service.save("https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref", context=self.context())
            failed = service.validate(context=self.context(), request_id="request-unavailable")
            self.assertEqual(failed["validation_state"], "failed")
            self.assertFalse(failed["enabled"])
            self.assertEqual(failed["diagnostics"][0]["code"], "provider_unavailable")
            self.assertNotIn("provider details must not escape", json.dumps(failed))

    def test_transfer_and_backup_preserve_safe_integration_history(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source_path = root / "source.sqlite3"
            source = Store(source_path, workspace_key="workspace-a")
            JiraIntegrationService(source, self.env()).save(
                "https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref", context=self.context())
            snapshot = root / "transfer.json"
            export_sqlite(source_path, snapshot, workspace_key="workspace-a")
            target = Store(root / "target.sqlite3")
            import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)
            with target.connect() as db:
                self.assertEqual(db.execute("SELECT secret_reference, validation_state FROM jira_integration_revision").fetchone()[1], "unvalidated")
            backup = root / "backup"
            create_backup(source_path, backup, b"backup-authentication-key-1234", workspace_key="workspace-a")
            restored_path = root / "restore" / "restored.sqlite3"
            restore_backup(backup, restored_path, "incident_recovery", b"backup-authentication-key-1234")
            with Store(restored_path).connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_integration_audit").fetchone()[0], 1)

    def test_non_product_or_cross_workspace_cannot_read_status(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3", workspace_key="workspace-a")
            service = JiraIntegrationService(store, self.env())
            with self.assertRaises(AuthorizationDenied):
                service.current()
            service.save("https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref", context=self.context())
            with self.assertRaises(AuthorizationDenied):
                service.current(context=AuthorizationContext("local:analyst", "local", "workspace-a", "analyst"))
            with self.assertRaises(AuthorizationDenied):
                service.current(context=self.context("workspace-b"))
            with self.assertRaises(AuthorizationDenied):
                service.current(context=self.context(entities=frozenset({"Payments"})))

    def test_integration_revisions_and_audit_are_immutable(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3", workspace_key="workspace-a")
            JiraIntegrationService(store, self.env()).save(
                "https://sandbox.atlassian.net", "PROJ", "Story", "jira-secret-ref", context=self.context())
            with store.connect() as db:
                with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                    db.execute("UPDATE jira_integration_revision SET project_key='OTHER'")
                with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                    db.execute("DELETE FROM jira_integration_audit")

    def test_settings_route_is_csrf_protected_and_product_workspace_only(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3")
            app = application(store, "password", named_accounts=[
                Account("product", "product", "password"), Account("analyst", "analyst", "password"),
            ])

            def request(user, path, fields=None):
                env = {}
                setup_testing_defaults(env)
                body = urlencode(fields or {}).encode()
                env.update(PATH_INFO=path, REQUEST_METHOD="POST" if fields is not None else "GET",
                           CONTENT_LENGTH=str(len(body)), CONTENT_TYPE="application/x-www-form-urlencoded",
                           HTTP_AUTHORIZATION="Basic " + b64encode(f"{user}:password".encode()).decode())
                env["wsgi.input"] = BytesIO(body)
                result = {}
                def start(status, headers):
                    result["status"] = int(status.split()[0])
                    result["headers"] = dict(headers)
                response = b"".join(app(env, start))
                return result, response

            denied, _ = request("analyst", "/settings/jira")
            self.assertEqual(denied["status"], 404)
            response, body = request("product", "/settings/jira")
            self.assertEqual(response["status"], 200)
            import re
            token = re.search(rb'name="token" value="([^"]+)"', body).group(1).decode()
            rejected, _ = request("product", "/settings/jira", {
                "token": "invalid-token", "action": "save", "site": "https://sandbox.atlassian.net",
                "project_key": "PROJ", "issue_type": "Story", "secret_reference": "jira-secret-ref",
            })
            self.assertEqual(rejected["status"], 403)
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM jira_integration_revision").fetchone()[0], 0)
            saved, _ = request("product", "/settings/jira", {
                "token": token, "action": "save", "site": "https://sandbox.atlassian.net",
                "project_key": "PROJ", "issue_type": "Story", "secret_reference": "jira-secret-ref",
            })
            self.assertEqual(saved["status"], 303)
            with patch.dict(os.environ, {"RBI_JIRA_SANDBOX_ALLOWLIST": "https://other.atlassian.net"}, clear=False):
                validated, _ = request("product", "/settings/jira", {"token": token, "action": "validate"})
                self.assertEqual(validated["status"], 303)
                enabled, _ = request("product", "/settings/jira", {"token": token, "action": "enable"})
                self.assertEqual(enabled["status"], 422)
                disabled, _ = request("product", "/settings/jira", {"token": token, "action": "disable"})
                self.assertEqual(disabled["status"], 303)
            with store.connect() as db:
                self.assertFalse(bool(db.execute(
                    "SELECT enabled FROM jira_integration_revision ORDER BY revision DESC LIMIT 1"
                ).fetchone()[0]))

    def test_oidc_workspace_wide_product_member_can_access_settings(self):
        from circular_app.identity import stable_identity_reference
        from circular_app.memberships import MembershipStore
        from tests.test_identity import IdentityTests, ISSUER, claims, token

        identity = IdentityTests()
        identity.setUp()
        self.addCleanup(identity.tearDown)
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3")
            identity_ref = stable_identity_reference(ISSUER, "product-sub")
            MembershipStore(store).add(identity_ref, ISSUER, "product", None, "oidc:bootstrap", "Jira access", "jira-1")
            app = application(
                store, None, named_accounts=[Account("product", "product", "unused", identity="product-sub")],
                auth_mode="oidc", identity_verifier=identity.verifier(now=1000),
            )
            env = {}
            setup_testing_defaults(env)
            env.update(PATH_INFO="/settings/jira", REQUEST_METHOD="GET", CONTENT_LENGTH="0",
                       CONTENT_TYPE="", HTTP_AUTHORIZATION="Bearer " + token(claims(sub="product-sub", username="product", exp=1600)),
                       **{"wsgi.input": BytesIO()})
            response = {}
            body = b"".join(app(env, lambda status, headers: response.update(status=int(status.split()[0]), headers=dict(headers))))
            self.assertEqual(response["status"], 200)
            self.assertIn(b"Jira sandbox status", body)


if __name__ == "__main__":
    unittest.main()
