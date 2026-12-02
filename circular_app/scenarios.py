"""Fail-closed representative scenario validation and release projections.

Scenario validation is deliberately a projection over immutable assessment and
delivery evidence.  It never changes an assessment, approval, export, or
provider handoff and never sends a provider request.
"""

from contextlib import closing
import hashlib
import json
import re
from secrets import token_hex

from .authorization import require_context
from .evidence import resolve_anchor
from .sources import IntakeError
from .workflow import active_stories, blockers


MANIFEST_FORMAT = "rbi-representative-scenarios-v1"
SCENARIO_KINDS = frozenset({"representative_pass", "abstention_case", "unsupported_claim", "incomplete_run"})
OUTCOMES = frozenset({"passed", "blocked", "incomplete"})
TRACE_KEYS = ("source", "anchors", "applicability", "gaps", "evidence", "approvals", "exports", "handoffs")
COVERAGE = frozenset({
    "rbi", "npci", "negative_applicability", "amendments", "dates", "scans", "tables",
    "missing_annexures", "conflicts", "invalid_citations", "unavailable_documents", "inadequate_evidence",
})
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
FORBIDDEN_KEYS = frozenset({"body_text", "source_text", "quote", "excerpt", "document", "prd", "raw"})


class ScenarioError(IntakeError):
    """A manifest or run cannot be safely accepted."""

    def __init__(self, message, code="scenario_invalid"):
        self.code = code
        super().__init__(message)


def _safe_code(value, field, optional=False):
    if optional and value in (None, ""):
        return None
    if not isinstance(value, str) or not CODE.fullmatch(value):
        raise ScenarioError(f"The scenario {field} is invalid.", "scenario_invalid")
    return value


def _positive_int(value, field, optional=False):
    if optional and value is None:
        return None
    if (isinstance(value, bool) or not isinstance(value, int)
            or value < 1 or value > 2**63 - 1):
        raise ScenarioError(f"The scenario {field} is invalid.", "scenario_invalid")
    return value


def _contains_forbidden(value):
    if isinstance(value, dict):
        return any(key.casefold() in FORBIDDEN_KEYS or _contains_forbidden(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_contains_forbidden(item) for item in value)
    return False


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def validate_manifest(manifest):
    """Validate and normalize a bounded, content-free scenario manifest."""
    if not isinstance(manifest, dict) or _contains_forbidden(manifest):
        raise ScenarioError("The scenario manifest is invalid.")
    allowed = {"format", "manifest_id", "version", "coverage", "scenarios"}
    if set(manifest) - allowed:
        raise ScenarioError("The scenario manifest contains unsupported fields.")
    if manifest.get("format", MANIFEST_FORMAT) != MANIFEST_FORMAT:
        raise ScenarioError("The scenario manifest format is unsupported.", "scenario_format")
    manifest_id = _safe_code(manifest.get("manifest_id"), "manifest identifier")
    version = _positive_int(manifest.get("version"), "manifest version")
    coverage = manifest.get("coverage")
    if not isinstance(coverage, list) or not coverage or len(coverage) > 32:
        raise ScenarioError("The scenario coverage declaration is invalid.")
    coverage = list(dict.fromkeys(_safe_code(item, "coverage code") for item in coverage))
    missing_coverage = sorted(COVERAGE - set(coverage))
    if missing_coverage:
        raise ScenarioError("The representative corpus is missing required coverage.", "coverage_incomplete")
    scenarios = manifest.get("scenarios")
    if not isinstance(scenarios, list) or not 1 <= len(scenarios) <= 100:
        raise ScenarioError("The scenario manifest must contain between one and one hundred scenarios.")
    normalized = []
    seen = set()
    for entry in scenarios:
        if not isinstance(entry, dict) or _contains_forbidden(entry):
            raise ScenarioError("A scenario entry is invalid.")
        allowed_entry = {"scenario_id", "kind", "issuer", "expected_outcome", "assessment", "revision",
                         "source_id", "required_traces", "expected_blocker_codes", "coverage"}
        if set(entry) - allowed_entry:
            raise ScenarioError("A scenario entry contains unsupported fields.")
        scenario_id = _safe_code(entry.get("scenario_id"), "identifier")
        if scenario_id in seen:
            raise ScenarioError("Scenario identifiers must be unique.", "scenario_conflict")
        seen.add(scenario_id)
        kind = entry.get("kind")
        if kind not in SCENARIO_KINDS:
            raise ScenarioError("A scenario kind is unsupported.")
        expected = entry.get("expected_outcome")
        if expected == "pass":
            expected = "passed"
        if expected not in OUTCOMES:
            raise ScenarioError("A scenario expected outcome is unsupported.")
        required = entry.get("required_traces", list(TRACE_KEYS))
        if not isinstance(required, list) or not required or any(item not in TRACE_KEYS for item in required):
            raise ScenarioError("A scenario trace requirement is invalid.")
        expected_codes = entry.get("expected_blocker_codes", [])
        if not isinstance(expected_codes, list) or any(_safe_code(item, "blocker code") is None for item in expected_codes):
            raise ScenarioError("A scenario blocker expectation is invalid.")
        scenario_coverage = entry.get("coverage", [])
        if not isinstance(scenario_coverage, list) or any(item not in COVERAGE for item in scenario_coverage):
            raise ScenarioError("A scenario coverage code is invalid.")
        if expected in {"blocked", "incomplete"} and kind in {"abstention_case", "unsupported_claim"} and not expected_codes:
            raise ScenarioError("A blocked scenario must declare its expected blocker code.", "blocker_expectation_missing")
        issuer = _safe_code(entry.get("issuer"), "issuer", optional=True)
        if "rbi" in scenario_coverage and issuer != "RBI":
            raise ScenarioError("An RBI scenario must identify RBI as its issuer.", "issuer_mismatch")
        if "npci" in scenario_coverage and issuer != "NPCI":
            raise ScenarioError("An NPCI scenario must identify NPCI as its issuer.", "issuer_mismatch")
        if entry.get("assessment") is not None and entry.get("source_id") is None:
            raise ScenarioError("A pinned assessment scenario requires a source ID.", "source_pin_missing")
        normalized.append({
            "scenario_id": scenario_id,
            "kind": kind,
            "issuer": issuer,
            "expected_outcome": expected,
            "assessment": _positive_int(entry.get("assessment"), "assessment", optional=True),
            "revision": _positive_int(entry.get("revision"), "revision", optional=True),
            "source_id": _positive_int(entry.get("source_id"), "source ID", optional=True),
            "required_traces": list(dict.fromkeys(required)),
            "expected_blocker_codes": list(dict.fromkeys(expected_codes)),
            "coverage": list(dict.fromkeys(scenario_coverage)),
        })
    kinds = {entry["kind"] for entry in normalized}
    if kinds != SCENARIO_KINDS:
        raise ScenarioError("The corpus must include pass, abstention, unsupported-claim, and incomplete scenarios.",
                            "coverage_incomplete")
    scenario_coverage = {code for entry in normalized for code in entry["coverage"]}
    missing_scenario_coverage = sorted(COVERAGE - scenario_coverage)
    if missing_scenario_coverage:
        raise ScenarioError("The scenarios do not exercise every declared coverage class.", "coverage_incomplete")
    return {"format": MANIFEST_FORMAT, "manifest_id": manifest_id, "version": version,
            "coverage": coverage, "scenarios": normalized}


def _fingerprint(manifest_id, version, scenario):
    return hashlib.sha256(_canonical({"manifest_id": manifest_id, "version": version, "scenario": scenario}).encode()).hexdigest()


def _safe_trace_state(status, code=None):
    result = {"status": status}
    if code:
        result["blocker_code"] = code
    return result


def _decision_is_current(decision, revision):
    """Accept an approval pinned at or before a non-mutating export revision."""
    return (isinstance(decision, dict) and isinstance(decision.get("revision"), int)
            and 1 <= decision["revision"] <= revision)


def _finish(scenario, observed_outcome, trace, blocker_code=None, blockers=None):
    blockers = list(dict.fromkeys([code for code in (blockers or []) if CODE.fullmatch(code)]))
    if blocker_code and blocker_code not in blockers:
        blockers.insert(0, blocker_code)
    status = observed_outcome
    expected_codes = set(scenario.get("expected_blocker_codes", []))
    if expected_codes and not expected_codes.intersection(blockers):
        status = "failed"
        blockers.insert(0, "unexpected_blocker")
    if scenario["expected_outcome"] != observed_outcome:
        status = "failed"
        blockers.insert(0, "unexpected_outcome")
    return {"status": status, "observed_outcome": observed_outcome,
            "blocker_code": blockers[0] if blockers else None,
            "trace": {**trace, "blockers": list(dict.fromkeys(blockers))}}


def _unsupported_claims(data, source):
    claims = []
    for row in (data.get("obligations") or []) + (data.get("post_approval_proposals") or []):
        if not isinstance(row, dict) or row.get("state") == "Rejected":
            continue
        anchor = resolve_anchor(source["body_text"], row.get("quote", ""), data.get("parse_result_id"))
        if (row.get("validation_state") == "blocked" or row.get("anchor_valid") is False
                or not row.get("anchor_hash") or not anchor["valid"]
                or row.get("anchor_hash") != anchor["anchor_hash"]
                or row.get("anchor_id") != anchor["anchor_id"]
                or (row.get("parse_result_id") and row.get("parse_result_id") != data.get("parse_result_id"))):
            claims.append(row)
    return claims


class ScenarioService:
    """Workspace-owned scenario manifests, immutable results, and checklist projections."""

    def __init__(self, store):
        self.store = store
        self.workspace_key = store.workspace_key

    def _write_context(self, context):
        return require_context(context, self.store, roles={"compliance", "product"})

    def _read_context(self, context):
        return require_context(context, self.store, roles={"analyst", "compliance", "product", "audit"})

    def register(self, manifest, actor, context=None, request_id=None):
        current = self._write_context(context)
        normalized = validate_manifest(manifest)
        request_id = request_id if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id) else token_hex(16)
        encoded = _canonical(normalized)
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        with closing(self.store.connect()) as db, db:
            duplicate = db.execute(
                "SELECT version FROM scenario_manifest WHERE workspace_key=? AND manifest_id=? AND digest=?",
                (self.workspace_key, normalized["manifest_id"], digest),
            ).fetchone()
            if duplicate and duplicate["version"] != normalized["version"]:
                raise ScenarioError("The manifest content is already registered at another version.", "scenario_conflict")
            row = db.execute(
                "SELECT * FROM scenario_manifest WHERE workspace_key=? AND manifest_id=? AND version=?",
                (self.workspace_key, normalized["manifest_id"], normalized["version"]),
            ).fetchone()
            if row:
                if row["digest"] != digest:
                    raise ScenarioError("The manifest version is already bound to different inputs.", "scenario_conflict")
                return self._manifest_result(row, reused=True)
            db.execute(
                """INSERT INTO scenario_manifest
                   (manifest_id, workspace_key, version, digest, manifest, actor_ref, request_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (normalized["manifest_id"], self.workspace_key, normalized["version"], digest, encoded,
                 current.identity_ref if current else actor, request_id),
            )
            row = db.execute(
                "SELECT * FROM scenario_manifest WHERE workspace_key=? AND manifest_id=? AND version=?",
                (self.workspace_key, normalized["manifest_id"], normalized["version"]),
            ).fetchone()
        return self._manifest_result(row, reused=False)

    @staticmethod
    def _manifest_result(row, reused=False):
        return {"manifest_id": row["manifest_id"], "version": row["version"], "digest": row["digest"],
                "created_at": row["created_at"], "reused": reused}

    def manifests(self, context=None):
        self._read_context(context)
        with closing(self.store.connect()) as db:
            return [dict(row) for row in db.execute(
                "SELECT manifest_id, version, digest, actor_ref, request_id, created_at FROM scenario_manifest "
                "WHERE workspace_key=? ORDER BY created_at DESC, version DESC", (self.workspace_key,)
            )]

    def _manifest_row(self, db, manifest_id, version=None):
        if version is None:
            return db.execute(
                "SELECT * FROM scenario_manifest WHERE workspace_key=? AND manifest_id=? ORDER BY version DESC LIMIT 1",
                (self.workspace_key, manifest_id),
            ).fetchone()
        return db.execute(
            "SELECT * FROM scenario_manifest WHERE workspace_key=? AND manifest_id=? AND version=?",
            (self.workspace_key, manifest_id, version),
        ).fetchone()

    def run(self, manifest, actor, context=None, request_id=None):
        current = self._write_context(context)
        normalized = validate_manifest(manifest)
        self.register(normalized, actor, context=current, request_id=request_id)
        request_id = request_id if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id) else token_hex(16)
        with closing(self.store.connect()) as db, db:
            manifest_row = self._manifest_row(db, normalized["manifest_id"], normalized["version"])
            results = []
            for scenario in normalized["scenarios"]:
                fingerprint = _fingerprint(normalized["manifest_id"], normalized["version"], scenario)
                existing = db.execute(
                    "SELECT * FROM scenario_run WHERE workspace_key=? AND manifest_id=? AND manifest_version=? AND scenario_id=?",
                    (self.workspace_key, normalized["manifest_id"], normalized["version"], scenario["scenario_id"]),
                ).fetchone()
                if existing:
                    if existing["scenario_fingerprint"] != fingerprint:
                        raise ScenarioError("The repeated scenario input conflicts with its immutable result.", "scenario_conflict")
                    results.append(self._run_result(existing, reused=True))
                    continue
                evaluated = self._evaluate(db, scenario, current)
                run_id = "srun_" + hashlib.sha256(
                    (self.workspace_key + fingerprint + request_id).encode()
                ).hexdigest()[:32]
                db.execute(
                    """INSERT INTO scenario_run
                       (run_id, manifest_id, manifest_version, workspace_key, scenario_id, scenario_fingerprint,
                        assessment, assessment_revision, source_id, status, expected_outcome,
                        observed_outcome, blocker_code, trace, actor_ref, request_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (run_id, normalized["manifest_id"], normalized["version"], self.workspace_key, scenario["scenario_id"], fingerprint,
                     scenario.get("assessment"), scenario.get("revision"), scenario.get("source_id"),
                     evaluated["status"], scenario["expected_outcome"], evaluated["observed_outcome"],
                     evaluated.get("blocker_code"), _canonical(evaluated["trace"]),
                     current.identity_ref if current else actor, request_id),
                )
                row = db.execute("SELECT * FROM scenario_run WHERE run_id=?", (run_id,)).fetchone()
                results.append(self._run_result(row, reused=False))
            return self._checklist_from_rows(manifest_row, results)

    def _evaluate(self, db, scenario, context):
        trace = {key: _safe_trace_state("not_run") for key in TRACE_KEYS}
        blockers_found = []
        assessment = scenario.get("assessment")
        revision = scenario.get("revision")
        if assessment is None or revision is None:
            return _finish(scenario, "incomplete", trace, "missing_assessment_pin")
        row = db.execute(
            "SELECT * FROM assessment_revision WHERE workspace_key=? AND assessment=? AND revision=?",
            (self.workspace_key, assessment, revision),
        ).fetchone()
        if not row:
            trace["source"] = _safe_trace_state("missing", "assessment_unavailable")
            return _finish(scenario, "incomplete", trace, "assessment_unavailable")
        try:
            data = json.loads(row["payload"])
        except (TypeError, ValueError, UnicodeError):
            return _finish(scenario, "incomplete", trace, "assessment_malformed")
        if not isinstance(data, dict):
            return _finish(scenario, "incomplete", trace, "assessment_malformed")
        if (not isinstance(data.get("obligations"), list)
                or not isinstance(data.get("dependencies"), list)
                or not isinstance(data.get("dates"), list)
                or not isinstance(data.get("gaps"), list)
                or not isinstance(data.get("exports"), list)
                or not isinstance(data.get("jira"), dict)
                or any(data.get(name) is not None and not isinstance(data.get(name), dict)
                       for name in ("compliance", "product_approval"))):
            return _finish(scenario, "incomplete", trace, "assessment_malformed")
        require_context(context, self.store, entity=data.get("entity"), revision=revision,
                        roles={"compliance", "product"})
        source_id = data.get("source_id")
        source = db.execute("SELECT * FROM source WHERE workspace_key=? AND id=?", (self.workspace_key, source_id)).fetchone()
        if not source:
            trace["source"] = _safe_trace_state("missing", "source_unavailable")
            return _finish(scenario, "blocked", trace, "source_unavailable")
        if scenario.get("source_id") is not None and scenario["source_id"] != source_id:
            blockers_found.append("source_pin_mismatch")
        source_pinned = (data.get("source_version") == source["version"] and data.get("source_digest") == source["digest"]
                         and data.get("parse_result_id") == source["parse_result_id"])
        if not source_pinned:
            blockers_found.append("stale_source_pin")
        if scenario.get("issuer") and scenario["issuer"].casefold() != source["publisher"].casefold():
            blockers_found.append("issuer_mismatch")
        trace["source"] = {
            **_safe_trace_state("passed" if source_pinned and source["body_text"] else "failed",
                                None if source_pinned and source["body_text"] else "source_unresolved"),
            "source_id": source["id"], "version": source["version"], "digest": source["digest"],
            "parse_result_id": source["parse_result_id"], "publisher": source["publisher"],
        }

        active = [item for item in (data.get("obligations") or []) if isinstance(item, dict) and item.get("state") != "Rejected"]
        anchor_issues = []
        for item in active:
            anchor = resolve_anchor(source["body_text"], item.get("quote", ""), data.get("parse_result_id"))
            if (not anchor["valid"] or item.get("anchor_valid") is False or item.get("anchor_hash") != anchor["anchor_hash"]
                    or item.get("anchor_id") != anchor["anchor_id"]
                    or (item.get("parse_result_id") and item.get("parse_result_id") != data.get("parse_result_id"))):
                anchor_issues.append(anchor.get("code") or "stale_evidence")
        if not active:
            anchor_issues.append("no_obligations")
        trace["anchors"] = {
            **_safe_trace_state("passed" if not anchor_issues else "failed", anchor_issues[0] if anchor_issues else None),
            "count": len(active),
            "anchor_ids": [item.get("anchor_id") for item in active if item.get("anchor_id")],
        }
        if anchor_issues:
            blockers_found.extend(anchor_issues)

        applicability_issues = [item for item in active if item.get("state") != "Confirmed" or item.get("applicability", "Needs review") == "Needs review"]
        trace["applicability"] = {
            **_safe_trace_state("passed" if not applicability_issues else "failed",
                                "applicability_unresolved" if applicability_issues else None),
            "count": len(active),
            "states": sorted({item.get("applicability", "Needs review") for item in active}),
        }
        if applicability_issues:
            blockers_found.append("applicability_unresolved")

        gap_issues = []
        active_ids = {item.get("id") for item in active}
        for gap in data.get("gaps") or []:
            if not isinstance(gap, dict) or gap.get("obligation") not in active_ids or gap.get("blocking") == "yes":
                gap_issues.append("gap_unresolved")
            elif not all(gap.get(name) for name in ("owner", "reason", "next_action")):
                gap_issues.append("gap_incomplete")
        trace["gaps"] = {
            **_safe_trace_state("passed" if not gap_issues else "failed", gap_issues[0] if gap_issues else None),
            "count": len(data["gaps"]), "ids": [item.get("id") for item in data["gaps"] if isinstance(item, dict)],
        }
        blockers_found.extend(gap_issues)

        evidence_issues = [gap for gap in data.get("gaps") or [] if gap.get("blocking") == "no" and gap.get("verification") not in {None, "Verified"}]
        trace["evidence"] = {
            **_safe_trace_state("passed" if not evidence_issues else "failed",
                                "evidence_unverified" if evidence_issues else None),
            "verified_gap_ids": [item.get("id") for item in data["gaps"]
                                 if isinstance(item, dict) and item.get("verification") == "Verified"],
        }
        if evidence_issues:
            blockers_found.append("evidence_unverified")

        compliance = _decision_is_current(data.get("compliance"), revision)
        product = _decision_is_current(data.get("product_approval"), revision)
        trace["approvals"] = {
            **_safe_trace_state("passed" if compliance and product else "failed",
                                "approval_missing" if not compliance or not product else None),
            "compliance_revision": data.get("compliance", {}).get("revision") if compliance else None,
            "product_revision": data.get("product_approval", {}).get("revision") if product else None,
        }
        if not compliance or not product:
            blockers_found.append("approval_missing")

        exports = [item for item in (data.get("exports") or []) if isinstance(item, dict)]
        export_rows = [item for item in exports
                       if isinstance(item.get("revision"), int) and item.get("revision") <= revision
                       and item.get("source_id") == source_id
                        and item.get("approval_revision") in {
                            data.get("compliance", {}).get("revision"),
                            data.get("product_approval", {}).get("revision"),
                        }]
        export_ok = bool(export_rows)
        trace["exports"] = {
            **_safe_trace_state("passed" if export_ok else "failed", "export_missing" if not export_ok else None),
            "types": sorted({item.get("type") for item in export_rows if isinstance(item.get("type"), str)}),
            "revisions": sorted({item.get("revision") for item in export_rows}),
        }
        if not export_ok:
            blockers_found.append("export_missing")

        preview_rows = db.execute(
            "SELECT snapshot_id FROM jira_preview_snapshot WHERE workspace_key=? AND assessment=? AND assessment_revision=? AND eligible=1",
            (self.workspace_key, assessment, revision),
        ).fetchall()
        intent_rows = db.execute(
            "SELECT intent_id FROM jira_creation_intent WHERE workspace_key=? AND assessment=? AND assessment_revision=?",
            (self.workspace_key, assessment, revision),
        ).fetchall()
        if row["event"] in {"export_report", "export_csv"}:
            intent_rows = db.execute(
                "SELECT intent_id FROM jira_creation_intent WHERE workspace_key=? AND assessment=? AND assessment_revision<?",
                (self.workspace_key, assessment, revision),
            ).fetchall() or intent_rows
        fixture_handoff = any(
            isinstance(item, dict) and item.get("status") in {"previewed", "created", "succeeded"}
            for item in (data.get("jira") or {}).values()
        )
        handoff_ok = bool(preview_rows or intent_rows or fixture_handoff)
        trace["handoffs"] = {
            **_safe_trace_state("passed" if handoff_ok else "failed", "handoff_missing" if not handoff_ok else None),
            "preview_snapshot_ids": [item["snapshot_id"] for item in preview_rows],
            "intent_ids": [item["intent_id"] for item in intent_rows],
        }
        if not handoff_ok:
            blockers_found.append("handoff_missing")

        unsupported_draft = _unsupported_claims(data, source)
        approved_data = {**data, "post_approval_proposals": []}
        unsupported_approved_rows = _unsupported_claims(approved_data, source) if compliance else []
        unsupported_approved = len(unsupported_approved_rows)
        unsupported_exported = len(unsupported_approved_rows) if export_ok else 0
        trace["unsupported"] = {"draft": len(unsupported_draft), "approved": unsupported_approved,
                                  "exported": unsupported_exported}
        if unsupported_approved:
            blockers_found.append("unsupported_approved_claim")
        if unsupported_exported:
            blockers_found.append("unsupported_exported_claim")

        workflow_issues = blockers(data)
        if workflow_issues:
            blockers_found.append("workflow_blocked")
        required = scenario["required_traces"]
        missing = [key for key in required if trace[key]["status"] != "passed"]
        if missing:
            blockers_found.extend(f"trace_{key}_missing" for key in missing)
        unique_blockers = list(dict.fromkeys(code for code in blockers_found if CODE.fullmatch(code)))
        observed = "passed" if not unique_blockers else "blocked"
        return _finish(scenario, observed, trace, blockers=unique_blockers)

    @staticmethod
    def _run_result(row, reused=False):
        try:
            trace = json.loads(row["trace"])
        except (TypeError, ValueError, UnicodeError):
            trace = {"unsupported": {}, "blockers": ["trace_malformed"]}
        if not isinstance(trace, dict):
            trace = {"unsupported": {}, "blockers": ["trace_malformed"]}
        return {"run_id": row["run_id"], "scenario_id": row["scenario_id"], "scenario_fingerprint": row["scenario_fingerprint"],
                "status": row["status"],
                "expected_outcome": row["expected_outcome"], "observed_outcome": row["observed_outcome"],
                "blocker_code": row["blocker_code"], "trace": trace, "created_at": row["created_at"], "reused": reused}

    def checklist(self, manifest_id=None, version=None, context=None, security=None,
                  security_manifest_id=None, security_version=None, recovery_performance=None,
                  recovery_performance_id=None):
        current = self._read_context(context)
        with closing(self.store.connect()) as db:
            if manifest_id is None:
                row = db.execute("SELECT * FROM scenario_manifest WHERE workspace_key=? ORDER BY created_at DESC, version DESC LIMIT 1",
                                 (self.workspace_key,)).fetchone()
            else:
                row = self._manifest_row(db, manifest_id, version)
            if not row:
                result = {"status": "incomplete", "manifest": None, "scenario_count": 0, "passed": 0,
                        "blocked": 0, "incomplete": 0, "failed": 0, "scenarios": [],
                        "blockers": ["manifest_unavailable"], "unsupported_approved": 0, "unsupported_exported": 0}
                return self._with_security(result, security, current, security_manifest_id, security_version,
                                           recovery_performance, recovery_performance_id)
            rows = db.execute("SELECT * FROM scenario_run WHERE workspace_key=? AND manifest_id=? AND manifest_version=? ORDER BY id",
                              (self.workspace_key, row["manifest_id"], row["version"])).fetchall()
            visible = []
            for item in rows:
                if current.entities is not None:
                    assessment = db.execute(
                        "SELECT payload FROM assessment_revision WHERE workspace_key=? AND assessment=? AND revision=?",
                        (self.workspace_key, item["assessment"], item["assessment_revision"]),
                    ).fetchone()
                    if not assessment:
                        continue
                    try:
                        entity = json.loads(assessment["payload"]).get("entity")
                    except (TypeError, ValueError, UnicodeError):
                        continue
                    if not current.permits(entity):
                        continue
                visible.append(self._run_result(item))
            return self._with_security(self._checklist_from_rows(row, visible), security, current,
                                       security_manifest_id, security_version, recovery_performance,
                                       recovery_performance_id)

    @staticmethod
    def _with_security(checklist, security, context, security_manifest_id=None, security_version=None,
                       recovery_performance=None, recovery_performance_id=None):
        checklist = dict(checklist)
        if security is not None:
            security_checklist = security.checklist(manifest_id=security_manifest_id, version=security_version,
                                                    context=context)
            checklist["security"] = security_checklist
            if security_checklist["status"] != "ready":
                checklist["blockers"] = list(checklist.get("blockers", []))
                checklist["blockers"].extend(
                    f"security_{item.get('code', 'blocked') if isinstance(item, dict) else item}"
                    for item in security_checklist.get("blockers", [])
                )
                checklist["blockers"] = list(dict.fromkeys(checklist["blockers"]))
                checklist["status"] = "blocked" if (
                    checklist.get("status") == "blocked" or security_checklist["status"] == "blocked"
                ) else "incomplete"
        if recovery_performance is not None:
            recovery_checklist = recovery_performance.checklist(acceptance_id=recovery_performance_id, context=context)
            checklist = dict(checklist)
            checklist["recovery_performance"] = recovery_checklist
            if recovery_checklist["status"] != "ready":
                checklist["blockers"] = list(checklist.get("blockers", []))
                checklist["blockers"].extend(
                    f"recovery_performance_{item.get('code', 'blocked') if isinstance(item, dict) else item}"
                    for item in recovery_checklist.get("blockers", [])
                )
                checklist["blockers"] = list(dict.fromkeys(checklist["blockers"]))
                checklist["status"] = "blocked" if (
                    checklist.get("status") == "blocked" or recovery_checklist["status"] == "blocked"
                ) else "incomplete"
        return checklist

    def _checklist_from_rows(self, manifest_row, results):
        blockers_found = []
        expected = {}
        try:
            normalized = validate_manifest(json.loads(manifest_row["manifest"]))
            expected = {item["scenario_id"]: item for item in normalized["scenarios"]}
        except (TypeError, ValueError, UnicodeError, ScenarioError):
            blockers_found.append("manifest_malformed")
        seen = set()
        for item in results:
            expected_item = expected.get(item["scenario_id"])
            seen.add(item["scenario_id"])
            if expected_item is None:
                blockers_found.append(f"scenario_{item['scenario_id']}_undeclared")
            elif (item.get("expected_outcome") != expected_item["expected_outcome"]
                  or item.get("scenario_fingerprint")
                  != _fingerprint(manifest_row["manifest_id"], manifest_row["version"], expected_item)):
                blockers_found.append(f"scenario_{item['scenario_id']}_identity_mismatch")
            if item["status"] in {"blocked", "incomplete", "failed"}:
                blockers_found.append(f"scenario_{item['scenario_id']}_{item['status']}")
        for scenario_id in sorted(set(expected) - seen):
            blockers_found.append(f"scenario_{scenario_id}_missing")
        unsupported_approved = sum(int(item["trace"].get("unsupported", {}).get("approved", 0))
                                   if isinstance(item["trace"].get("unsupported", {}), dict) else 0
                                   for item in results)
        unsupported_exported = sum(int(item["trace"].get("unsupported", {}).get("exported", 0))
                                   if isinstance(item["trace"].get("unsupported", {}), dict) else 0
                                   for item in results)
        if unsupported_approved:
            blockers_found.append("unsupported_approved_claim")
        if unsupported_exported:
            blockers_found.append("unsupported_exported_claim")
        scenario_count = len(results)
        expected_count = len(expected)
        if scenario_count != expected_count:
            blockers_found.append("scenario_set_incomplete")
        blockers_found = list(dict.fromkeys(blockers_found))
        return {
            "status": "ready" if scenario_count == expected_count and not blockers_found else "blocked" if manifest_row else "incomplete",
            "manifest": {"manifest_id": manifest_row["manifest_id"], "version": manifest_row["version"],
                         "digest": manifest_row["digest"], "created_at": manifest_row["created_at"]} if manifest_row else None,
            "scenario_count": scenario_count, "passed": sum(item["status"] == "passed" for item in results),
            "blocked": sum(item["status"] == "blocked" for item in results),
            "incomplete": sum(item["status"] == "incomplete" for item in results),
            "failed": sum(item["status"] == "failed" for item in results),
            "unsupported_approved": unsupported_approved, "unsupported_exported": unsupported_exported,
            "blockers": blockers_found, "scenarios": results,
        }


def run_scenarios(store, manifest, actor, context=None, request_id=None):
    """Convenience API for controlled pilot callers."""
    return ScenarioService(store).run(manifest, actor, context=context, request_id=request_id)
