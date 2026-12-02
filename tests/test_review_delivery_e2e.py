"""Exercise assessment and delivery gates through the authenticated WSGI application."""

from base64 import b64encode
import csv
import copy
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from circular_app.__main__ import application
from circular_app.access import Account
from circular_app.sources import Store
from circular_app.telemetry import configure_logging


class ReviewDeliveryE2ETests(unittest.TestCase):
    password = "fixture-password"
    quote = "Payment providers must retain the reference."
    url = "https://www.npci.org.in/circular"

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.env_patch = patch.dict("os.environ", {
            "RBI_CSV_MAPPING": "", "RBI_WORKSPACE_URL": "",
            "RBI_REPORT_PRODUCT_APPROVAL": "0", "RBI_JIRA_ENABLED": "0",
        })
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.store = Store(Path(directory.name) / "workspace.sqlite3")
        accounts = [
            self.account("Asha", "analyst"),
            self.account("Ravi", "compliance", "Payments"),
            self.account("Nita", "compliance", "Payments"),
            self.account("Dev", "product", "Payments"),
            self.account("ProductAdmin", "product"),
            self.account("Mira", "audit", "Payments"),
            self.account("Other", "audit", "Other"),
        ]
        raw = (
            f"<h1>NPCI fixture</h1><p>{self.quote}</p>"
            "<p>The publication provides operational context for verification review "
            "retention reporting owners dates evidence approvals and product controls.</p>"
        ).encode()
        self.log_stream = StringIO()
        logger = configure_logging()
        logger.handlers[0].stream = self.log_stream
        self.app = validator(application(
            self.store, self.password, lambda url: (url, "text/html", raw),
            named_accounts=accounts, logger=logger,
        ))
        _, _, home = self.request("Asha", "/")
        self.token = re.search(rb'name="token" value="([^"]+)"', home)[1].decode()
        status, headers, _ = self.request("Asha", "/sources", {"url": self.url, "token": self.token})
        self.assertEqual((status, headers["Location"]), (303, "/sources/1"))
        status, headers, _ = self.request("Asha", "/assessments", {
            "token": self.token, "source_id": "1", "entity": "Payments",
            "product": "UPI", "classification": "Payment provider",
            "owner": "Asha", "baseline": "Store the reference.", "profile": "Payment provider",
        })
        self.assertEqual((status, headers["Location"]), (303, "/assessments/1"))
        self.revision = 1
        self.assessment_id = 1

    def account(self, name, role, *entities):
        return Account(name, role, self.password, frozenset(entities) if entities else None)

    def request(self, user, url, fields=None):
        target = urlsplit(url)
        env = {}
        setup_testing_defaults(env)
        body = urlencode(fields or {}).encode()
        env.update(
            PATH_INFO=target.path, QUERY_STRING=target.query,
            REQUEST_METHOD="POST" if fields is not None else "GET",
            CONTENT_LENGTH=str(len(body)), CONTENT_TYPE="application/x-www-form-urlencoded",
            HTTP_AUTHORIZATION="Basic " + b64encode(f"{user}:{self.password}".encode()).decode(),
        )
        env["wsgi.input"] = BytesIO(body)
        response = {}

        def start(status, headers):
            response.update(status=int(status.split()[0]), headers=dict(headers))
            return lambda _: None

        iterable = self.app(env, start)
        try:
            body = b"".join(iterable)
        finally:
            iterable.close()
        return response["status"], response["headers"], body

    def action(self, user, operation, expected=303, **fields):
        status, headers, body = self.request(user, f"/assessments/{self.assessment_id}/{operation}", {
            "token": self.token, "revision": str(self.revision), **fields,
        })
        self.assertEqual(status, expected, body.decode(errors="replace"))
        if expected == 303 or (expected == 200 and operation.startswith("export_")):
            self.revision += 1
        return headers, body

    def approve_scope(self):
        self.action("Asha", "obligation", quote=self.quote, action="Retain the reference")
        self.action("Ravi", "disposition", target="1", decision="Confirmed",
                    applicability="Applicable", reason="Exact citation and scoped role reviewed.")
        self.action("Asha", "gap", obligation="1", feature="Reference storage", owner="Payments",
                    reason="Baseline includes storage.", next_action="Test reference storage.",
                    excerpt="Store the reference.", classification="Covered in baseline", blocking="no")
        self.action("Asha", "submit", reviewer="Ravi")
        _, refused = self.action("Nita", "compliance", expected=422,
                                  decision="approve", date_disposition="No scoped deadline in fixture.", reason="Attempt by unassigned reviewer.")
        self.assertIn(b"assigned to a different reviewer", refused)
        self.action("Ravi", "compliance", decision="approve", date_disposition="No scoped deadline in fixture.", reason="Scope reviewed.")

    def test_annexure_candidate_appears_with_quote_owner_and_blocking_status(self):
        second_url = "https://www.npci.org.in/annexure-fixture"
        source_id, _ = self.store.save(second_url, second_url, "NPCI", "text/html",
                                       b"<p>Refer to Annexure C for the reporting fields.</p>")
        status, headers, _ = self.request("Asha", "/assessments", {
            "token": self.token, "source_id": str(source_id), "entity": "Payments",
            "product": "Other UPI", "classification": "Payment provider",
            "owner": "Asha", "baseline": "Store the reference.",
        })
        self.assertEqual((status, headers["Location"]), (303, "/assessments/2"))
        _, _, detail = self.request("Asha", "/assessments/2")
        self.assertIn(b"Annexure C", detail)
        self.assertIn(b"Not located in extracted text", detail)
        self.assertIn(b"Refer to Annexure C for the reporting fields.", detail)
        self.assertIn(b"owner: Compliance; status: unresolved", detail)
        _, _, source = self.request("Asha", f"/sources/{source_id}")
        self.assertIn(b"Download original publication", source)
        self.assertIn(b"Not located in extracted text", source)

    def test_source_status_limitation_blocks_compliance_route(self):
        with self.store.connect() as db:
            db.execute("UPDATE source SET parse_status = ? WHERE id = 1", ("Needs manual inspection",))
        status, headers, _ = self.request("Asha", "/assessments", {
            "token": self.token, "source_id": "1", "entity": "Payments",
            "product": "Manual review product", "classification": "Payment provider",
            "owner": "Asha", "baseline": "Store the reference.",
        })
        self.assertEqual((status, headers["Location"]), (303, "/assessments/2"))
        self.assessment_id, self.revision = 2, 1
        self.action("Asha", "obligation", quote=self.quote, action="Retain the reference")
        self.action("Ravi", "disposition", target="1", decision="Confirmed",
                    applicability="Applicable", reason="Exact citation reviewed.")
        self.action("Asha", "dependency", target="1", kind="Source coverage",
                    reason="Assign coverage review.", information_owner="Asha", blocking="yes")
        self.action("Asha", "submit", reviewer="Ravi")
        _, blocked = self.action("Ravi", "compliance", expected=422,
                                 decision="approve", date_disposition="No scoped deadline.",
                                 reason="Attempt while source limitation remains.")
        self.assertIn(b"Unresolved material source dependency", blocked)

    def test_grouped_gaps_remain_traceable_in_csv_route(self):
        self.action("Asha", "obligation", quote=self.quote, action="Retain the reference")
        self.action("Asha", "obligation", quote=self.quote, action="Validate the reference")
        for target in ("1", "2"):
            self.action("Ravi", "disposition", target=target, decision="Confirmed",
                        applicability="Applicable", reason="Exact citation reviewed.")
        for obligation, feature in (("1", "Reference storage"), ("2", "Reference validation")):
            self.action("Asha", "gap", obligation=obligation, feature=feature, owner="Payments",
                        reason="Baseline includes it.", next_action="Test it.",
                        excerpt="Store the reference.", classification="Covered in baseline", blocking="no")
        self.action("Asha", "submit", reviewer="Ravi")
        self.action("Ravi", "compliance", decision="approve", date_disposition="No scoped deadline.",
                    reason="Scope reviewed.")
        for gap_id, title in (("1", "Store reference"), ("2", "Validate reference")):
            self.action("Dev", "story", gap_id=gap_id, title=title, description="Exercise copy path",
                        acceptance_criteria="Given a reference\nThen handle it", owner="Payments",
                        verification_method="Regression test", date_reason="No external deadline")
        self.action("Dev", "group", target="1", second="2", title="Handle references")
        self.action("Dev", "story", target="3", gap_id="1", title="Handle references",
                    description="Exercise copy path", acceptance_criteria="Given a reference\nThen handle it",
                    owner="Payments", verification_method="Regression test", date_reason="No external deadline")
        self.action("Dev", "product_submit")
        self.action("Dev", "product", reason="Ready to implement.")
        _, payload = self.action("Dev", "export_csv", expected=200)
        row = next(csv.DictReader(StringIO(payload.decode())))
        self.assertIn("#gap-1", row["Gap"])
        self.assertIn("#gap-2", row["Gap"])

    def test_named_reviews_gate_report_and_csv_and_preserve_approved_history(self):
        self.assertEqual(self.request("Mira", "/assessments/1")[0], 404)
        self.action("Dev", "export_csv", expected=422)
        self.action("Ravi", "export_report", expected=422)
        self.approve_scope()
        criteria = "Given the reference exists,\nThen retain it."
        story = {
            "gap_id": "1", "title": "=Logical summary", "description": "Store the reference",
            "acceptance_criteria": criteria, "owner": "Payments",
            "verification_method": "Regression test", "date_reason": "No external deadline",
        }
        self.action("Dev", "story", **story)

        headers, report = self.action("Ravi", "export_report", expected=200)
        self.assertEqual(headers["Content-Type"], "application/json")
        report = json.loads(report)
        self.assertEqual(report["exported_by"], "Ravi")
        self.assertEqual(report["compliance"]["actor"], "Ravi")
        self.assertEqual(report["stories"], [])
        self.assertNotIn("source_text", report)

        self.action("Dev", "preview_csv", expected=422)
        self.action("Dev", "product_submit")
        self.action("Dev", "product", reason="Ready to implement.")
        approved_revision = self.revision
        with patch.dict("os.environ", {"RBI_CSV_MAPPING": '{"title":"Summary"}'}):
            _, invalid_mapping = self.action("Dev", "preview_csv", expected=422)
            self.assertIn(b"CSV mapping requires story ID", invalid_mapping)
            self.action("Dev", "export_csv", expected=422)
        _, disabled_jira = self.action("Dev", "jira_create", expected=422, story="1")
        self.assertIn(b"Direct Jira is disabled", disabled_jira)
        _, preview = self.action("Dev", "preview_csv", expected=200)
        self.assertIn(b"Acceptance Criteria", preview)
        self.assertIn(b"Given the reference exists,", preview)

        headers, payload = self.action("Dev", "export_csv", expected=200)
        self.assertTrue(headers["Content-Type"].startswith("text/csv"))
        rows = list(csv.DictReader(StringIO(payload.decode())))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Story ID"], "1-1")
        self.assertEqual(rows[0]["Summary"], "'=Logical summary")
        self.assertEqual(rows[0]["Acceptance Criteria"], criteria)
        self.assertEqual(rows[0]["Status"], "Product approved")
        self.assertIn(f"?revision={approved_revision}#gap-1", rows[0]["Gap"])

        _, report = self.action("Dev", "export_report", expected=200)
        report = json.loads(report)
        self.assertEqual(report["product_approval"]["actor"], "Dev")
        self.assertEqual(len(report["stories"]), 1)

        old, _, snapshot = self.request("Mira", f"/assessments/1?revision={approved_revision}")
        self.assertEqual(old, 200)
        self.assertIn(b"Product approved", snapshot)
        self.action("Dev", "story", target="1", **{**story, "title": "Revised work"})
        self.action("Dev", "export_csv", expected=422)
        _, _, historical = self.request("Mira", f"/assessments/1?revision={approved_revision}")
        self.assertIn(b"Product approved", historical)
        self.assertNotIn(b"Revised work", historical)
        self.assertEqual(self.request("Other", f"/assessments/1?revision={approved_revision}")[0], 404)
        self.assertEqual(self.request("Other", "/sources/1/original")[0], 404)
        self.assertEqual(self.request("Mira", "/sources/1/original")[0], 200)

    def test_audit_user_is_read_only_after_compliance_approval(self):
        self.approve_scope()
        self.assertEqual(self.request("Mira", "/assessments")[0], 200)
        status, _, _ = self.request("Mira", f"/assessments/{self.assessment_id}/obligation", {
            "token": self.token, "revision": str(self.revision),
            "quote": self.quote, "action": "Attempted audit mutation",
        })
        self.assertEqual(status, 403)
        self.assertEqual(self.request("Mira", "/catalog")[0], 404)

    def test_release_checklist_route_requires_role_and_returns_safe_json(self):
        status, _, page = self.request("ProductAdmin", "/pilot/release-checklist")
        self.assertEqual(status, 200)
        self.assertIn(b"Release checklist", page)
        coverage = [
            "rbi", "npci", "negative_applicability", "amendments", "dates", "scans", "tables",
            "missing_annexures", "conflicts", "invalid_citations", "unavailable_documents", "inadequate_evidence",
        ]
        manifest = {
            "format": "rbi-representative-scenarios-v1", "manifest_id": "route-corpus", "version": 1,
            "coverage": coverage,
            "scenarios": [
                {"scenario_id": "pass", "kind": "representative_pass", "expected_outcome": "incomplete",
                 "issuer": "RBI", "assessment": 99, "revision": 1, "source_id": 1, "coverage": ["rbi"]},
                {"scenario_id": "abstain", "kind": "abstention_case", "expected_outcome": "incomplete",
                 "issuer": "NPCI", "expected_blocker_codes": ["assessment_unavailable"], "assessment": 98, "revision": 1, "source_id": 1, "coverage": ["npci", "scans", "tables", "missing_annexures", "conflicts", "invalid_citations"]},
                {"scenario_id": "unsupported", "kind": "unsupported_claim", "expected_outcome": "incomplete",
                 "expected_blocker_codes": ["assessment_unavailable"], "assessment": 97, "revision": 1, "source_id": 1, "coverage": ["unavailable_documents", "inadequate_evidence"]},
                {"scenario_id": "incomplete", "kind": "incomplete_run", "expected_outcome": "incomplete",
                 "assessment": 96, "revision": 1, "source_id": 1, "coverage": ["negative_applicability", "amendments", "dates"]},
            ],
        }
        status, headers, _ = self.request("ProductAdmin", "/pilot/release-checklist", {
            "token": self.token, "manifest": json.dumps(manifest),
        })
        self.assertEqual((status, headers.get("Location")), (303, "/pilot/release-checklist"))
        status, headers, body = self.request("ProductAdmin", "/pilot/release-checklist?format=json")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        payload = json.loads(body)
        self.assertEqual(payload["manifest"]["manifest_id"], "route-corpus")
        self.assertNotIn("source_text", body.decode())
        security_categories = (
            ("authentication", "passed"), ("grants", "passed"), ("links", "passed"),
            ("objects", "passed"), ("exports", "passed"), ("jobs", "passed"),
            ("secrets", "passed"), ("cross_tenant", "denied"), ("audit", "denied"),
        )
        security_controls = [{
            "test_id": f"route-{category}", "control_code": f"{category}-boundary",
            "category": category, "mandatory": True, "expected_outcome": expected,
            "evidence_source": "deterministic_local", "owner": "security-owner",
            "next_action": "Review the bounded result.",
        } for category, expected in security_categories]
        security_manifest = {
            "format": "rbi-security-acceptance-v1", "manifest_id": "route-security", "version": 1,
            "evidence_mode": "deterministic_local",
            "scope": {"workspace_key": self.store.workspace_key},
            "controls": security_controls,
        }
        security_result = [{
            "test_id": control["test_id"], "control_code": control["control_code"],
            "outcome": control["expected_outcome"], "evidence_source": "deterministic_local",
            "correlation_id": f"route-security-{index}", "actor_ref": "local:ProductAdmin",
            "workspace_key": self.store.workspace_key, "timestamp": "2026-12-02T00:00:00Z",
            "audit_code": "access.denied" if control["expected_outcome"] == "denied" else None,
            "audit_recorded": control["expected_outcome"] == "denied", "disclosed": False,
            "owner": "security-owner", "next_action": "Review the bounded result.",
        } for index, control in enumerate(security_controls, start=1)]
        status, headers, _ = self.request("ProductAdmin", "/pilot/release-checklist", {
            "token": self.token, "security_manifest": json.dumps(security_manifest),
            "security_results": json.dumps(security_result),
        })
        self.assertEqual((status, headers.get("Location")), (303, "/pilot/release-checklist"))
        status, _, body = self.request("ProductAdmin", "/pilot/release-checklist?format=json")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["security"]["status"], "ready")
        self.assertIn("route-security-1", body.decode())
        self.assertNotIn("password", body.decode().lower())
        recovery_performance = {
            "recovery": {
                "workspace_key": self.store.workspace_key, "backup_id": "route-backup",
                "evidence_source": "deterministic_local", "status": "succeeded",
                "failure_injection": "passed",
                "rpo_seconds": 120, "rto_seconds": 240, "integrity": True,
                "readiness_status": "ready", "readiness_code": "service_ready",
                "operator_action": "quarterly_restore_drill", "owner": "operations-owner",
                "remediation": "Rerun the recovery drill if a target is missed.",
                "correlation_id": "route-recovery", "measured_at": "2026-12-02T00:00:00Z",
            },
            "performance": {
                "workspace_key": self.store.workspace_key, "evidence_source": "deterministic_local",
                "draft_time": {"p50_seconds": 120, "p95_seconds": 240, "cohort_size": 2},
                "queue_delay": {"p50_ms": 100, "p95_ms": 200, "sample_size": 2},
                "errors": {"numerator": 0, "denominator": 2},
                "retries": {"numerator": 0, "denominator": 2},
                "manual_review": {"numerator": 1, "denominator": 2},
                "scan_status": {"text": 2, "scan": 0, "other": 0},
                "correlation_id": "route-performance", "owner": "operations-owner",
                "remediation": "Collect another representative cohort.", "measured_at": "2026-12-02T00:00:00Z",
            },
        }
        status, headers, _ = self.request("ProductAdmin", "/pilot/release-checklist", {
            "token": self.token, "recovery_performance": json.dumps(recovery_performance),
        })
        self.assertEqual((status, headers.get("Location")), (303, "/pilot/release-checklist"))
        status, _, body = self.request("ProductAdmin", "/pilot/release-checklist?format=json")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["recovery_performance"]["status"], "ready")
        self.assertIn("route-recovery", body.decode())
        events = [json.loads(line) for line in self.log_stream.getvalue().splitlines() if line.strip()]
        acceptance_events = [event for event in events if event.get("event") == "recovery.performance.acceptance"]
        self.assertTrue(acceptance_events)
        self.assertEqual(acceptance_events[-1]["acceptance_status"], "ready")
        self.assertEqual(acceptance_events[-1]["recovery_evidence_source"], "deterministic_local")
        self.assertEqual(acceptance_events[-1]["performance_evidence_source"], "deterministic_local")
        self.assertNotIn("source_text", self.log_stream.getvalue())
        blocked_recovery = copy.deepcopy(recovery_performance)
        blocked_recovery["recovery"]["rpo_seconds"] = 86_401
        status, headers, _ = self.request("ProductAdmin", "/pilot/release-checklist", {
            "token": self.token, "recovery_performance": json.dumps(blocked_recovery),
        })
        self.assertEqual((status, headers.get("Location")), (303, "/pilot/release-checklist"))
        status, _, body = self.request("ProductAdmin", "/pilot/release-checklist?format=json")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["recovery_performance"]["status"], "blocked")
        self.assertEqual(payload["status"], "blocked")
        self.assertIn("recovery_performance_target_missed", payload["blockers"], payload)
        blocked_manifest = copy.deepcopy(security_manifest)
        blocked_manifest["version"] = 2
        blocked_results = copy.deepcopy(security_result)
        blocked_results[0]["outcome"] = "failed"
        status, headers, _ = self.request("ProductAdmin", "/pilot/release-checklist", {
            "token": self.token, "security_manifest": json.dumps(blocked_manifest),
            "security_results": json.dumps(blocked_results),
        })
        self.assertEqual((status, headers.get("Location")), (303, "/pilot/release-checklist"))
        status, _, body = self.request("ProductAdmin", "/pilot/release-checklist?format=json")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["security"]["status"], "blocked")
        self.assertEqual(payload["status"], "blocked")
        self.assertIn("security_mandatory_result_mismatch", payload["blockers"])
        status, _, body = self.request(
            "ProductAdmin",
            "/pilot/release-checklist?format=json&manifest_id=route-corpus&version=1"
            "&security_manifest_id=route-security&security_version=1",
        )
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["manifest"]["manifest_id"], "route-corpus")
        self.assertEqual(payload["security"]["manifest"]["version"], 1)
        self.assertEqual(payload["security"]["status"], "ready")
        self.assertEqual(self.request("Other", "/pilot/release-checklist", {
            "token": self.token, "manifest": json.dumps(manifest),
        })[0], 404)

    def test_enabled_jira_route_previews_and_persists_outcome(self):
        from circular_app.authorization import AuthorizationContext
        from circular_app.delivery import JiraConfig, JiraFieldMetadataResult, JiraIntegrationService, JiraOutcome, JiraValidationResult

        self.approve_scope()
        self.action("Dev", "story", gap_id="1", title="Route story", description="Exercise the route",
                    acceptance_criteria="Given the route\nThen persist the outcome", owner="Payments",
                    verification_method="Route test", date_reason="No external deadline")
        self.action("Dev", "product_submit")
        self.action("Dev", "product", reason="Ready for the configured destination.")
        config = JiraConfig("https://example.atlassian.net", "dev@example.com", "fixture-secret", "PROJ", "Story")

        class FakeClient:
            calls = []

            def __init__(self):
                self.config = config

            def preview(self, story, _marker):
                return {"fields": {"summary": story["title"]}}

            def create(self, _story, _marker):
                return JiraOutcome("created", key="PROJ-1", url="https://example.atlassian.net/browse/PROJ-1")

            def create_field_metadata(self):
                return JiraFieldMetadataResult("valid", fields=())

            def preview_diagnostics(self, story, marker, _field_metadata):
                return {"fields": {"summary": story["title"], "labels": [marker]}}, []

            def create_payload(self, _payload, _marker):
                type(self).calls.append(True)
                return JiraOutcome("created", key="PROJ-1")

        class ValidClient:
            def __init__(self, client_config):
                self.config = client_config

            def validate_target(self):
                return JiraValidationResult(
                    "valid", project_id="10001", project_key="PROJ", issue_type_id="10002",
                    issue_type_name="Story", credential_version=self.config.credential_version,
                    diagnostics=(), validated_at="2026-12-02T00:00:00Z",
                )

        with patch.dict("os.environ", {
            "RBI_JIRA_ENABLED": "1", "RBI_JIRA_BASE_URL": config.base_url,
            "RBI_JIRA_EMAIL": config.email, "RBI_JIRA_API_TOKEN": config.api_token,
            "RBI_JIRA_PROJECT": config.project, "RBI_JIRA_ISSUE_TYPE": config.issue_type,
            "RBI_JIRA_SANDBOX_ALLOWLIST": config.base_url,
            "RBI_JIRA_SECRET_REFERENCE": "jira-secret-ref",
            "RBI_JIRA_CREDENTIALS_JSON": json.dumps({"email": config.email, "api_token": config.api_token}),
            "RBI_JIRA_CREDENTIAL_VERSION": "credential-v1",
            "RBI_WORKSPACE_URL": "https://workspace.example",
        }), patch("circular_app.delivery.JiraClient", return_value=FakeClient()):
            integration = JiraIntegrationService(self.store, dict(os.environ), ValidClient)
            product_context = AuthorizationContext("local:ProductAdmin", "local", self.store.workspace_key, "product")
            integration.save(config.base_url, config.project, config.issue_type, "jira-secret-ref", context=product_context)
            integration.validate(context=product_context)
            integration.enable(context=product_context)
            status, _, preview = self.request("ProductAdmin", "/assessments/1/jira_preview", {
                "token": self.token, "revision": str(self.revision), "story": "1",
            })
            self.assertEqual(status, 200)
            self.assertIn(b"Jira payload preview", preview)
            status, _, _ = self.request("ProductAdmin", "/assessments/1/jira_create", {
                "token": self.token, "revision": str(self.revision), "story": "1",
            })
            self.assertEqual(status, 422)
            status, _, mapping_preview = self.request("ProductAdmin", "/assessments/1/jira_mapping_preview", {
                "token": self.token, "revision": str(self.revision),
            })
            self.assertEqual(status, 200, mapping_preview.decode(errors="replace"))
            snapshot_id = re.search(rb"jprev_[a-f0-9]{32}", mapping_preview)[0].decode()
            status, headers, create_body = self.request("ProductAdmin", "/assessments/1/jira_create", {
                "token": self.token, "revision": str(self.revision), "story": "1",
                "snapshot": snapshot_id, "idempotency_key": "route-dispatch-1",
            })
            self.assertEqual((status, headers.get("Location")), (303, "/assessments/1"), create_body.decode(errors="replace"))
        with self.store.connect() as db:
            intent = db.execute("SELECT story_id, snapshot_id FROM jira_creation_intent").fetchone()
            outcome = db.execute("SELECT status, issue_key FROM jira_dispatch_outcome").fetchone()
        self.assertEqual(tuple(intent), ("1", snapshot_id))
        self.assertEqual(tuple(outcome), ("succeeded", "PROJ-1"))
        self.assertEqual(FakeClient.calls, [True])

    def test_audit_retention_is_enforced_at_http_boundary(self):
        self.approve_scope()
        with self.store.connect() as db:
            db.execute("UPDATE assessment_revision SET created='2000-01-01 00:00:00' "
                       "WHERE assessment=1 AND revision < ?", (self.revision,))
        accounts = [
            self.account("Asha", "analyst"), self.account("Ravi", "compliance", "Payments"),
            self.account("Nita", "compliance", "Payments"), self.account("Dev", "product", "Payments"),
            self.account("Mira", "audit", "Payments"), self.account("Other", "audit", "Other"),
        ]
        with patch.dict("os.environ", {"RBI_AUDIT_RETENTION_DAYS": "30"}):
            self.app = validator(application(self.store, self.password, named_accounts=accounts))
            self.assertEqual(self.request("Mira", "/assessments/1?revision=1")[0], 404)
            self.assertEqual(self.request("Mira", f"/assessments/1?revision={self.revision}")[0], 200)

    def test_review_blocker_stops_assigned_compliance_approval(self):
        self.action("Asha", "obligation", quote=self.quote, action="Retain the reference")
        self.action("Ravi", "disposition", target="1", decision="Confirmed",
                    applicability="Applicable", reason="Exact citation reviewed.")
        self.action("Asha", "dependency", kind="Annexure", reason="Annexure not available.", blocking="yes")
        _, unassigned = self.action("Asha", "submit", expected=422, reviewer="Ravi")
        self.assertIn(b"Assign an owner", unassigned)
        self.action("Asha", "dependency", target="1", kind="Annexure",
                    reason="Annexure not available.", blocking="yes", information_owner="Asha")
        self.action("Asha", "submit", reviewer="Ravi")
        _, refused = self.action("Ravi", "compliance", expected=422,
                                  decision="approve", date_disposition="No scoped deadline in fixture.", reason="Attempt with missing annexure.")
        self.assertIn(b"Unresolved material source dependency", refused)

        status, headers, _ = self.request("Asha", "/assessments", {
            "token": self.token, "source_id": "1", "entity": "Payments",
            "product": "Separate payment product", "classification": "Payment provider",
            "owner": "Asha", "baseline": "Store the reference.", "profile": "Payment provider",
        })
        self.assertEqual((status, headers["Location"]), (303, "/assessments/2"))
        self.assessment_id, self.revision = 2, 1
        self.approve_scope()
        _, _, separate = self.request("Mira", "/assessments/2")
        self.assertIn(b"Compliance approved", separate)
        self.assertEqual(self.request("Mira", "/assessments/1")[0], 404)
