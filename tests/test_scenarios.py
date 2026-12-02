"""Representative regulatory scenario and release-checklist coverage."""

import copy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from circular_app.authorization import AuthorizationContext, AuthorizationDenied
from circular_app.evidence import resolve_anchor
from circular_app.migrations.transfer import export_sqlite, import_snapshot
from circular_app.migrations import MigrationError
from circular_app.scenarios import ScenarioError, ScenarioService, validate_manifest
from circular_app.sources import Store
from circular_app.workflow import Workflow


def manifest(scenarios):
    coverage_by_kind = {
        "representative_pass": ["rbi", "negative_applicability", "amendments", "dates"],
        "abstention_case": ["npci", "scans", "tables", "missing_annexures", "conflicts", "invalid_citations"],
        "unsupported_claim": ["unavailable_documents", "inadequate_evidence"],
        "incomplete_run": [],
    }
    scenarios = [
        {**scenario,
         "issuer": scenario.get("issuer") or ("RBI" if "rbi" in scenario.get("coverage", coverage_by_kind[scenario["kind"]])
                                                 else "NPCI" if "npci" in scenario.get("coverage", coverage_by_kind[scenario["kind"]])
                                                 else None),
         "coverage": scenario.get("coverage", coverage_by_kind[scenario["kind"]]),
         "expected_blocker_codes": scenario.get("expected_blocker_codes") or
             (["assessment_unavailable"] if scenario["kind"] in {"abstention_case", "unsupported_claim"} else [])}
        for scenario in scenarios
    ]
    return {
        "format": "rbi-representative-scenarios-v1",
        "manifest_id": "pilot-corpus",
        "version": 1,
        "coverage": [
            "rbi", "npci", "negative_applicability", "amendments", "dates", "scans", "tables",
            "missing_annexures", "conflicts", "invalid_citations", "unavailable_documents", "inadequate_evidence",
        ],
        "scenarios": scenarios,
    }


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Store(self.root / "workspace.sqlite3")
        self.source_id, _ = self.store.save(
            "https://rbi.org.in/scenario", "https://rbi.org.in/scenario", "RBI", "text/html",
            b"<h1>Scenario fixture</h1><p>The bank shall maintain effective controls.</p>",
        )
        source = self.store.get(self.source_id)
        self.quote = "The bank shall maintain effective controls."
        self.base_data = {
            "source_id": self.source_id, "source_version": source["version"], "source_digest": source["digest"],
            "parse_result_id": source["parse_result_id"], "source_text": source["body_text"], "entity": "bank-a",
            "product": "payments", "owner": "owner", "classification": "material", "profile": "profile",
            "baseline": "baseline", "obligations": [{
                "id": 1, "quote": self.quote, "action": "Maintain controls", "state": "Confirmed",
                "applicability": "Applicable", "anchor_valid": True,
            }],
            "dependencies": [], "dates": [], "gaps": [{
                "id": 1, "obligation": 1, "feature": "Controls", "owner": "owner", "reason": "Evidence is available.",
                "next_action": "Keep controls current.", "classification": "Missing from baseline", "blocking": "no",
                "verification": "Verified",
            }],
            "stories": [{"id": 1, "title": "Controls", "description": "Maintain controls", "acceptance_criteria": "Controls exist",
                         "owner": "owner", "verification_method": "Review", "superseded": False}],
            "state": "Product approved", "compliance": {"actor": "compliance", "revision": 1},
            "product_approval": {"actor": "product", "revision": 1},
            "exports": [{"type": "export_report", "revision": 1, "source_id": self.source_id,
                         "approval_revision": 1}],
            "jira": {"1-1": {"status": "previewed"}}, "validation_state": "valid", "blocker_code": None,
        }
        anchor = resolve_anchor(source["body_text"], self.quote, source["parse_result_id"])
        self.base_data["obligations"][0].update(
            anchor_id=anchor["anchor_id"], anchor_hash=anchor["anchor_hash"],
            anchor_offset=anchor["offset"], parse_result_id=source["parse_result_id"],
        )
        with self.store.connect() as db, db:
            Workflow.insert(db, 1, 1, self.base_data, "compliance", "fixture", self.store.workspace_key)
        self.service = ScenarioService(self.store)

    def scenario(self, scenario_id, kind, expected, assessment=1, revision=1, **extra):
        row = {"scenario_id": scenario_id, "kind": kind, "expected_outcome": expected,
               "assessment": assessment, "revision": revision, "source_id": self.source_id, **extra}
        return row

    def test_representative_pass_records_complete_trace_and_redacts_content(self):
        result = self.service.run(manifest([
            self.scenario("pass", "representative_pass", "passed"),
            self.scenario("blocked", "abstention_case", "blocked", assessment=2, revision=1,
                          expected_blocker_codes=["assessment_unavailable"]),
            self.scenario("unsupported", "unsupported_claim", "blocked", assessment=3, revision=1,
                          expected_blocker_codes=["assessment_unavailable"]),
            self.scenario("incomplete", "incomplete_run", "incomplete", assessment=4, revision=1),
        ]), "compliance", request_id="scenario-run")
        self.assertEqual(result["status"], "blocked")
        passed = next(row for row in result["scenarios"] if row["scenario_id"] == "pass")
        self.assertEqual(passed["status"], "passed")
        self.assertEqual(passed["trace"]["source"]["source_id"], self.source_id)
        self.assertEqual(passed["trace"]["source"]["digest"], self.store.get(self.source_id)["digest"])
        self.assertTrue(passed["trace"]["anchors"]["anchor_ids"])
        self.assertEqual(passed["trace"]["approvals"]["compliance_revision"], 1)
        self.assertEqual(passed["trace"]["exports"]["revisions"], [1])
        self.assertEqual(passed["trace"]["handoffs"]["intent_ids"], [])
        self.assertEqual(set(passed["trace"]) - {"unsupported"}, {
            "source", "anchors", "applicability", "gaps", "evidence", "approvals", "exports", "handoffs", "blockers",
        })
        encoded = json.dumps(result)
        self.assertNotIn("The bank shall", encoded)
        self.assertNotIn("source_text", encoded)

    def test_unsupported_claim_cannot_make_release_ready(self):
        unsupported = copy.deepcopy(self.base_data)
        unsupported["obligations"][0]["quote"] = "A claim not present in the source."
        with self.store.connect() as db, db:
            Workflow.insert(db, 2, 1, unsupported, "compliance", "fixture", self.store.workspace_key)
        result = self.service.run(manifest([
            self.scenario("pass", "representative_pass", "passed"),
            self.scenario("abstain", "abstention_case", "blocked", assessment=2, revision=1,
                          expected_blocker_codes=["anchor_unresolved"]),
            self.scenario("unsupported", "unsupported_claim", "blocked", assessment=2, revision=1,
                          expected_blocker_codes=["anchor_unresolved"]),
            self.scenario("incomplete", "incomplete_run", "incomplete", assessment=99, revision=1),
        ]), "compliance")
        self.assertEqual(result["unsupported_approved"], 2)
        self.assertEqual(result["unsupported_exported"], 2)
        self.assertIn("unsupported_approved_claim", result["blockers"])
        self.assertEqual(result["status"], "blocked")

    def test_post_approval_proposal_is_not_counted_as_approved_or_exported(self):
        post_approval = copy.deepcopy(self.base_data)
        post_approval["post_approval_proposals"] = [{
            "quote": "A claim not present in the source.", "action": "Unsupported proposal",
            "state": "Needs review", "anchor_valid": False, "validation_state": "blocked",
        }]
        with self.store.connect() as db, db:
            Workflow.insert(db, 2, 1, post_approval, "compliance", "fixture", self.store.workspace_key)
        result = self.service.run(manifest([
            self.scenario("pass", "representative_pass", "passed"),
            self.scenario("abstain", "abstention_case", "blocked", assessment=99, revision=1),
            self.scenario("unsupported", "unsupported_claim", "blocked", assessment=99, revision=1),
            self.scenario("incomplete", "incomplete_run", "incomplete", assessment=98, revision=1),
        ]), "compliance")
        passed = next(row for row in result["scenarios"] if row["scenario_id"] == "pass")
        self.assertEqual(passed["trace"]["unsupported"]["approved"], 0)
        self.assertEqual(passed["trace"]["unsupported"]["exported"], 0)

    def test_repeat_is_idempotent_and_conflicting_manifest_is_rejected(self):
        corpus = manifest([
            self.scenario("pass", "representative_pass", "passed"),
            self.scenario("abstain", "abstention_case", "blocked", assessment=99, revision=1),
            self.scenario("unsupported", "unsupported_claim", "blocked", assessment=99, revision=1),
            self.scenario("incomplete", "incomplete_run", "incomplete", assessment=99, revision=1),
        ])
        first = self.service.run(corpus, "compliance", request_id="first-run")
        second = self.service.run(corpus, "compliance", request_id="second-run")
        self.assertTrue(all(row["reused"] for row in second["scenarios"]))
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM scenario_run").fetchone()[0], 4)
        conflicting = copy.deepcopy(corpus)
        conflicting["scenarios"][0]["assessment"] = 77
        with self.assertRaisesRegex(ScenarioError, "already bound"):
            self.service.run(conflicting, "compliance")

    def test_manifest_rejects_content_and_cross_workspace_is_denied(self):
        with self.assertRaises(ScenarioError):
            validate_manifest({"manifest_id": "bad", "version": 1, "coverage": [], "scenarios": []})
        incomplete = manifest([
            self.scenario("pass", "representative_pass", "passed", coverage=["rbi"]),
            self.scenario("abstain", "abstention_case", "blocked", coverage=["npci"]),
            self.scenario("unsupported", "unsupported_claim", "blocked", coverage=["invalid_citations"]),
            self.scenario("incomplete", "incomplete_run", "incomplete", coverage=["dates"]),
        ])
        with self.assertRaisesRegex(ScenarioError, "every declared coverage"):
            validate_manifest(incomplete)
        context = AuthorizationContext("local:compliance", "local", self.store.workspace_key, "compliance")
        other = ScenarioService(self.store.scoped("workspace-b"))
        with self.assertRaises(AuthorizationDenied):
            other.checklist(context=context)

    def test_transfer_round_trip_preserves_manifest_and_results(self):
        corpus = manifest([
            self.scenario("pass", "representative_pass", "passed"),
            self.scenario("abstain", "abstention_case", "blocked", assessment=99, revision=1),
            self.scenario("unsupported", "unsupported_claim", "blocked", assessment=99, revision=1),
            self.scenario("incomplete", "incomplete_run", "incomplete", assessment=99, revision=1),
        ])
        self.service.run(corpus, "compliance")
        snapshot = self.root / "transfer.json"
        self.store.path.chmod(0o600)
        export_sqlite(self.store.path, snapshot)
        payload = json.loads(snapshot.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["tables"]["scenario_manifest"]), 1)
        self.assertEqual(len(payload["tables"]["scenario_run"]), 4)
        tampered = self.root / "tampered-transfer.json"
        tampered_payload = copy.deepcopy(payload)
        tampered_payload["tables"]["scenario_run"][0]["scenario_id"] = "undeclared"
        tampered.write_text(json.dumps(tampered_payload), encoding="utf-8")
        with self.assertRaises(MigrationError):
            import_snapshot(tampered, Store(self.root / "tampered.sqlite3").connect, "sqlite")
        target = Store(self.root / "target.sqlite3")
        import_snapshot(snapshot, target.connect, "sqlite", target.artifact_store)
        restored = ScenarioService(target.scoped(self.store.workspace_key)).checklist()
        self.assertEqual(restored["scenario_count"], 4)
        self.assertEqual(restored["status"], "blocked")

    def test_scenario_history_is_append_only(self):
        corpus = manifest([
            self.scenario("pass", "representative_pass", "passed"),
            self.scenario("abstain", "abstention_case", "blocked", assessment=99, revision=1),
            self.scenario("unsupported", "unsupported_claim", "blocked", assessment=99, revision=1),
            self.scenario("incomplete", "incomplete_run", "incomplete", assessment=99, revision=1),
        ])
        self.service.run(corpus, "compliance")
        with self.store.connect() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE scenario_manifest SET version=version+1 WHERE manifest_id='pilot-corpus'")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM scenario_run WHERE scenario_id='pass'")


if __name__ == "__main__":
    unittest.main()
