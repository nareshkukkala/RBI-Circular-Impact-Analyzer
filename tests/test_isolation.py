"""Story 3.3 two-workspace and stale-background authorization matrix."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from circular_app.authorization import AuthorizationContext, AuthorizationDenied, BackgroundAuthorizationEnvelope, resolve_context
from circular_app.artifacts import ArtifactDenied, ArtifactScope, LocalArtifactStore
from circular_app.catalog import Catalog
from circular_app.memberships import MembershipStore
from circular_app.pilot import Pilot
from circular_app.sources import Store
from circular_app.workflow import Workflow


IDENTITY = "oidc:" + "a" * 32
ISSUER = "https://issuer.example"
RAW = (b"<main>Reserve Bank requires the covered product to maintain records, "
       b"publish policy controls, notify customers, and retain evidence for review.</main>")


class IsolationTests(unittest.TestCase):
    def test_two_workspaces_keep_sources_catalog_assessments_and_observations_separate(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "shared.sqlite3"
            workspace_a = Store(path)
            workspace_b = Store(path, workspace_key="workspace-b")
            source_a, _ = workspace_a.save("https://rbi.org.in/shared", "https://rbi.org.in/shared", "RBI", "text/html", RAW)
            source_b, _ = workspace_b.save("https://rbi.org.in/shared", "https://rbi.org.in/shared", "RBI", "text/html", RAW)
            self.assertNotEqual(source_a, source_b)
            self.assertIsNone(workspace_b.get(source_a))
            self.assertIsNone(workspace_a.get(source_b))

            workflow_a = Workflow(workspace_a)
            workflow_b = Workflow(workspace_b)
            assessment_a = workflow_a.create(source_a, {
                "entity": "Entity A", "product": "payments", "owner": "owner",
                "classification": "material", "baseline": "baseline A",
            }, "analyst")
            assessment_b = workflow_b.create(source_b, {
                "entity": "Entity B", "product": "payments", "owner": "owner",
                "classification": "material", "baseline": "baseline B",
            }, "analyst")
            memberships_a = MembershipStore(workspace_a)
            memberships_b = MembershipStore(workspace_b)
            member_a = memberships_a.add(IDENTITY, ISSUER, "analyst", ["Entity A"], IDENTITY, "A access", "a-1")
            memberships_b.add(IDENTITY, ISSUER, "analyst", ["Entity B"], IDENTITY, "B access", "b-1")
            with self.assertRaises(AuthorizationDenied):
                resolve_context(workspace_a, IDENTITY, ISSUER)
            context_a = resolve_context(workspace_a, IDENTITY, ISSUER, workspace_a.workspace_key, "Entity A")
            context_b = resolve_context(workspace_b, IDENTITY, ISSUER, workspace_b.workspace_key, "Entity B")
            self.assertEqual(workflow_a.history(assessment_a, context=context_a)[0]["data"]["entity"], "Entity A")
            pinned = resolve_context(workspace_a, IDENTITY, ISSUER, workspace_a.workspace_key, "Entity A", revision=7)
            self.assertEqual(workflow_a.history(assessment_a, context=pinned), [])
            with self.assertRaises(AuthorizationDenied):
                workflow_a.history(assessment_a, context=pinned, revision=1)
            with self.assertRaises(AuthorizationDenied):
                workflow_b.history(assessment_b, context=context_a)
            with self.assertRaises(AuthorizationDenied):
                workflow_a.history(assessment_a, context=context_b)

            catalog_a = Catalog(workspace_a)
            catalog_a.save("profile", {
                "entity": "Entity A", "product": "payments", "owner": "owner", "classification": "material",
            }, "analyst", context=context_a)
            self.assertEqual(len(catalog_a.list("profile", context=context_a)), 1)
            self.assertEqual(len(Catalog(workspace_b).list("profile", context=context_b)), 0)

            compliance = "oidc:" + "b" * 32
            memberships_a.add(compliance, ISSUER, "compliance", None, IDENTITY, "Pilot access", "a-2")
            compliance_context = resolve_context(workspace_a, compliance, ISSUER, workspace_a.workspace_key)
            Pilot(workspace_a).record({
                "benchmark": "case-a", "segment": "payments", "metric": "completion",
                "numerator": "1", "denominator": "1",
            }, "compliance", context=compliance_context)
            self.assertEqual(len(Pilot(workspace_a).entries(context=compliance_context)), 1)
            self.assertEqual(len(Pilot(workspace_b).entries(context=context_b)), 0)

            memberships_a.deactivate(member_a.id, IDENTITY, "Revoked for isolation test", "a-3")
            with self.assertRaises(AuthorizationDenied):
                workflow_a.history(assessment_a, context=context_a)

    def test_background_envelope_revalidates_membership_and_pinned_scope(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3")
            memberships = MembershipStore(store)
            member = memberships.add(IDENTITY, ISSUER, "analyst", None, IDENTITY, "Job access", "job-1")
            context = resolve_context(store, IDENTITY, ISSUER, store.workspace_key, "Entity A", revision=7)
            envelope = context.envelope("parse_source", request_id="job-correlation")
            restored = BackgroundAuthorizationEnvelope.from_dict(envelope.as_dict())
            self.assertEqual(restored.workspace_key, store.workspace_key)
            self.assertEqual(restored.reauthorize(store).entity, "Entity A")
            memberships.deactivate(member.id, IDENTITY, "Revoked before execution", "job-2")
            with self.assertRaises(AuthorizationDenied):
                restored.reauthorize(store)
            self.assertNotIn("document", str(AuthorizationDenied()))

    def test_context_binds_actor_role_and_pins_catalog_history(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3")
            memberships = MembershipStore(store)
            identity = "oidc:" + "c" * 32
            member = memberships.add(identity, ISSUER, "analyst", None, identity, "Access", "r1")
            context = resolve_context(store, identity, ISSUER, store.workspace_key)
            catalog = Catalog(store)
            first = catalog.save("profile", {
                "entity": "Entity A", "product": "payments", "owner": "owner", "classification": "material",
            }, "analyst", context=context)
            memberships.update(member.id, "analyst", ["Entity A"], identity, "Scoped access", "r2")
            context = resolve_context(store, identity, ISSUER, store.workspace_key, "Entity A")
            with self.assertRaises(AuthorizationDenied):
                catalog.save("profile", first["data"], "admin", first["id"], first["version"], context=context)
            self.assertEqual(catalog.history("profile", first["id"], context=context)[0]["version"], 1)
            pinned = resolve_context(store, identity, ISSUER, store.workspace_key, "Entity A", revision=1)
            self.assertEqual(catalog.history("profile", first["id"], context=pinned)[0]["version"], 1)

    def test_artifact_context_and_complete_key_scope_are_enforced(self):
        with TemporaryDirectory() as temp:
            store = LocalArtifactStore(Path(temp) / "objects")
            scope = ArtifactScope("workspace-a", "assessment-evidence", assessment=7, revision=3, entity="Entity-A")
            digest = __import__("hashlib").sha256(b"evidence").hexdigest()
            key = f"workspaces/workspace-a/assessment-evidence/assessment/7/revision/3/entity/Entity-A/sha256/{digest}"
            context = AuthorizationContext("local:a", "local", "workspace-a", "analyst", frozenset({"Entity-A"}), entity="Entity-A", revision=3)
            store.put(key, b"evidence", "text/plain", {}, context=context)
            denied = AuthorizationContext("local:b", "local", "workspace-a", "analyst", frozenset({"Other"}))
            with self.assertRaises(ArtifactDenied):
                store.get(key, scope, context=denied)
            with self.assertRaises(ArtifactDenied):
                store.put(key.replace("Entity-A", "Other"), b"evidence", "text/plain", {}, context=context)
            with self.assertRaises(ArtifactDenied):
                store.put(key.replace("revision/3", "revision/4"), b"evidence", "text/plain", {}, context=context)


if __name__ == "__main__":
    unittest.main()
