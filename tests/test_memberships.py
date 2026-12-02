"""Workspace membership grants, request-time revocation, and transfer coverage."""

from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from circular_app.__main__ import application
from circular_app.access import Account
from circular_app.identity import stable_identity_reference
from circular_app.memberships import MembershipError, MembershipStore
from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.migrations import MigrationError
from circular_app.sources import Store
from tests.test_identity import IdentityTests, ISSUER, claims, token
from circular_app.workflow import Workflow


class MembershipTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_membership_versions_are_audited_and_scope_changes_apply_immediately(self):
        store = Store(Path(self.temp.name) / "workspace.sqlite3")
        memberships = MembershipStore(store)
        first = memberships.add("user-1", ISSUER, "analyst", None, "oidc:admin", "Initial access", "req-1")
        self.assertTrue(first.active)
        self.assertIsNone(first.entities)
        self.assertEqual(memberships.resolve(first.identity_ref, ISSUER).role, "analyst")
        with self.assertRaises(MembershipError):
            memberships.add("user-1", ISSUER, "audit", None, "oidc:admin", "Duplicate", "req-2")
        with store.connect() as db:
            db.execute(
                "INSERT INTO catalog_revision (kind, id, version, payload, actor) VALUES (?, ?, ?, ?, ?)",
                ("profile", 1, 1, json.dumps({"entity": "Payments"}), "admin"),
            )
        with self.assertRaises(MembershipError):
            memberships.update(first.id, "analyst", ["Unknown entity"], "oidc:admin", "Invalid grant", "req-3")
        limited = memberships.update(first.id, "analyst", ["Payments"], "oidc:admin", "Narrow scope", "req-4")
        self.assertEqual(limited.entities, frozenset({"Payments"}))
        with self.assertRaises(MembershipError):
            memberships.deactivate(first.id, "oidc:admin", "Stale request", "req-5")
        deactivated = memberships.deactivate(limited.id, "oidc:admin", "Access removed", "req-6")
        self.assertFalse(deactivated.active)
        self.assertIsNone(memberships.resolve(first.identity_ref, ISSUER))
        reactivated = memberships.reactivate(deactivated.id, "oidc:admin", "Access restored", "req-7")
        self.assertTrue(reactivated.active)
        self.assertEqual(reactivated.version, 4)
        self.assertEqual([row["action"] for row in memberships.audit_events(first.identity_ref)], ["reactivated", "deactivated", "updated", "added"])
        history = memberships.history(first.identity_ref)
        self.assertEqual([item.version for item in history], [4, 3, 2, 1])
        self.assertEqual(history[0].previous_id, history[1].id)
        self.assertTrue(all(item.workspace_key == store.workspace_key and item.issuer == ISSUER for item in history))
        audits = memberships.audit_events(first.identity_ref)
        self.assertEqual([row["request_id"] for row in audits], ["req-7", "req-6", "req-4", "req-1"])
        self.assertTrue(all(row["reason"] and row["created_at"] for row in audits))

    def test_memberships_round_trip_with_workspace_transfer(self):
        root = Path(self.temp.name)
        source = Store(root / "source.sqlite3")
        memberships = MembershipStore(source)
        created = memberships.add("user-2", ISSUER, "compliance", None, "oidc:admin", "Reviewer access", "req-7")
        with source.connect() as db:
            db.execute(
                "INSERT INTO catalog_revision (kind, id, version, payload, actor) VALUES (?, ?, ?, ?, ?)",
                ("profile", 1, 1, json.dumps({"entity": "Payments"}), "admin"),
            )
        created = memberships.update(created.id, "compliance", ["Payments"], "oidc:admin", "Scope narrowed", "req-8")
        created = memberships.deactivate(created.id, "oidc:admin", "Temporarily disabled", "req-9")
        created = memberships.reactivate(created.id, "oidc:admin", "Re-enabled", "req-10")
        source.path.chmod(0o600)
        snapshot = root / "workspace.json"
        export_sqlite(source.path, snapshot)
        target = Store(root / "target.sqlite3")
        import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)
        with target.connect() as db:
            row = db.execute("SELECT identity_ref, role, active FROM workspace_membership WHERE id = ?", (created.id,)).fetchone()
            audit = db.execute("SELECT action, actor_ref FROM membership_audit WHERE membership_id = ?", (created.id,)).fetchone()
            history_count = db.execute("SELECT COUNT(*) FROM workspace_membership WHERE identity_ref = ?", (created.identity_ref,)).fetchone()[0]
        self.assertEqual(tuple(row), (created.identity_ref, "compliance", 1))
        self.assertEqual(tuple(audit), ("reactivated", "oidc:admin"))
        self.assertEqual(history_count, 4)

        tampered = json.loads(snapshot.read_text(encoding="utf-8"))
        tampered["tables"]["workspace_membership"][-1]["grants"] = "not-json"
        bad_snapshot = root / "bad-workspace.json"
        bad_snapshot.write_text(json.dumps(tampered), encoding="utf-8")
        bad_snapshot.chmod(0o600)
        with self.assertRaises(MigrationError):
            import_snapshot(bad_snapshot, Store(root / "bad-target.sqlite3").connect, "sqlite")

    def test_hosted_settings_adds_and_revokes_identity_without_restart(self):
        identity = IdentityTests()
        identity.setUp()
        self.addCleanup(identity.tearDown)
        store = Store(Path(self.temp.name) / "hosted.sqlite3")
        app = application(
            store, None,
            named_accounts=[Account("admin", "compliance", "unused", identity="admin-sub")],
            auth_mode="oidc", identity_verifier=identity.verifier(now=1000),
        )
        source_id, _ = store.save(
            "https://rbi.org.in/membership", "https://rbi.org.in/membership", "RBI", "text/html",
            b"membership request boundary evidence words",
        )
        workflow = Workflow(store)
        for entity in ("Payments", "Lending"):
            workflow.create(source_id, {
                "entity": entity, "product": "UPI", "owner": "owner",
                "classification": "material", "baseline": "baseline",
            }, "admin")
        with store.connect() as db:
            db.execute(
                "INSERT INTO catalog_revision (kind, id, version, payload, actor) VALUES (?, ?, ?, ?, ?)",
                ("profile", 1, 1, json.dumps({"entity": "Payments"}), "admin"),
            )

        response, body = self.request(app, "/settings/memberships", token(claims(sub="admin-sub", username="admin", exp=1600)))
        self.assertEqual(response["status"], 200)
        self.assertIn(b"Add pre-created Cognito identity", body)
        csrf = body.split(b'name="token" value="', 1)[1].split(b'"', 1)[0].decode()
        response, _ = self.request(
            app, "/settings/memberships", token(claims(sub="admin-sub", username="admin", exp=1600)),
            method="POST", fields={
                "token": csrf, "action": "add", "identity": "user-2", "issuer": ISSUER,
                "role": "analyst", "entities": "Payments", "reason": "Pilot analyst",
            },
        )
        self.assertEqual(response["status"], 303)
        response, _ = self.request(app, "/settings/memberships", token(claims(sub="user-2", username="user-2", exp=1600)))
        self.assertEqual(response["status"], 404)
        response, body = self.request(app, "/assessments", token(claims(sub="user-2", username="user-2", exp=1600)))
        self.assertEqual(response["status"], 200)
        self.assertIn(b"Payments", body)
        self.assertNotIn(b"Lending", body)
        membership = MembershipStore(store).resolve(stable_identity_reference(ISSUER, "user-2"), ISSUER)
        self.assertIsNotNone(membership)
        response, _ = self.request(
            app, "/settings/memberships", token(claims(sub="admin-sub", username="admin", exp=1600)),
            method="POST", fields={
                "token": csrf, "action": "update", "membership_id": str(membership.id),
                "role": "compliance", "entities": "Payments", "reason": "Promoted reviewer",
            },
        )
        self.assertEqual(response["status"], 303)
        membership = MembershipStore(store).resolve(stable_identity_reference(ISSUER, "user-2"), ISSUER)
        self.assertEqual(membership.role, "compliance")
        response, _ = self.request(
            app, "/settings/memberships", token(claims(sub="admin-sub", username="admin", exp=1600)),
            method="POST", fields={
                "token": csrf, "action": "deactivate", "membership_id": str(membership.id),
                "reason": "Pilot ended",
            },
        )
        self.assertEqual(response["status"], 303)
        response, body = self.request(app, "/", token(claims(sub="user-2", username="user-2", exp=1600)))
        self.assertEqual(response["status"], 401)
        self.assertIn(b"Authentication required", body)
        inactive = next(item for item in MembershipStore(store).list_current() if item.identity_ref == membership.identity_ref)
        response, _ = self.request(
            app, "/settings/memberships", token(claims(sub="admin-sub", username="admin", exp=1600)),
            method="POST", fields={
                "token": csrf, "action": "reactivate", "membership_id": str(inactive.id),
                "reason": "Pilot resumed",
            },
        )
        self.assertEqual(response["status"], 303)
        self.assertTrue(MembershipStore(store).resolve(stable_identity_reference(ISSUER, "user-2"), ISSUER).active)
        response, _ = self.request(app, "/assessments", token(claims(sub="user-2", username="user-2", exp=1600)))
        self.assertEqual(response["status"], 200)
        response, body = self.request(app, "/", token(claims(sub="user-2", username="user-2", exp=1600)))
        self.assertEqual(response["status"], 303)
        response, _ = self.request(app, "/", token(claims(sub="unassigned", username="unassigned", exp=1600)))
        self.assertEqual(response["status"], 401)

    def test_http_workspace_selection_is_required_for_multi_workspace_identity(self):
        identity = IdentityTests()
        identity.setUp()
        self.addCleanup(identity.tearDown)
        store = Store(Path(self.temp.name) / "selected.sqlite3")
        other = store.scoped("workspace-b")
        source_a, _ = store.save("https://rbi.org.in/a", "https://rbi.org.in/a", "RBI", "text/html", b"<main>Workspace A evidence</main>")
        source_b, _ = other.save("https://rbi.org.in/b", "https://rbi.org.in/b", "RBI", "text/html", b"<main>Workspace B evidence</main>")
        Workflow(store).create(source_a, {"entity": "Entity A", "product": "Product A", "owner": "owner", "classification": "material", "baseline": "baseline"}, "analyst")
        Workflow(other).create(source_b, {"entity": "Entity B", "product": "Product B", "owner": "owner", "classification": "material", "baseline": "baseline"}, "analyst")
        verified = identity.verifier(now=1000).verify("Bearer " + token(claims(sub="multi", username="multi", exp=1600)))
        MembershipStore(store).add(verified.identity_reference, verified.issuer, "analyst", None, "oidc:admin", "A", "a")
        MembershipStore(other).add(verified.identity_reference, verified.issuer, "analyst", None, "oidc:admin", "B", "b")
        app = application(store, None, named_accounts=[], auth_mode="oidc", identity_verifier=identity.verifier(now=1000))
        bearer = token(claims(sub="multi", username="multi", exp=1600))
        response, body = self.request(app, "/assessments", bearer)
        self.assertEqual(response["status"], 200)
        self.assertIn(b"Select workspace", body)
        self.assertIn(b"workspace-b", body)
        csrf = body.split(b'name="token" value="', 1)[1].split(b'"', 1)[0].decode()
        response, _ = self.request(app, "/workspace/select", bearer, method="POST",
                                   fields={"token": csrf, "workspace_key": "workspace-b"})
        self.assertEqual(response["status"], 303)
        cookie = response["headers"]["Set-Cookie"].split(";", 1)[0]
        response, body = self.request(app, "/assessments", bearer, cookie=cookie)
        self.assertEqual(response["status"], 200)
        self.assertIn(b"Product B", body)
        self.assertNotIn(b"Product A", body)

    def request(self, app, path, bearer, method="GET", fields=None, workspace=None, cookie=None):
        payload = urlencode(fields or {}).encode()
        env = {}
        setup_testing_defaults(env)
        env.update(
            PATH_INFO=path, REQUEST_METHOD=method, CONTENT_LENGTH=str(len(payload)),
            CONTENT_TYPE="application/x-www-form-urlencoded", HTTP_AUTHORIZATION="Bearer " + bearer,
            **({"HTTP_X_WORKSPACE_KEY": workspace} if workspace else {}),
            **({"HTTP_COOKIE": cookie} if cookie else {}),
            **{"wsgi.input": BytesIO(payload)},
        )
        response = {}
        body = b"".join(app(env, lambda status, headers: response.update(status=int(status.split()[0]), headers=dict(headers))))
        return response, body


if __name__ == "__main__":
    unittest.main()
