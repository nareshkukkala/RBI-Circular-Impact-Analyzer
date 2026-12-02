"""Fail-closed, content-safe security acceptance evidence.

The security acceptance runner records evidence about controls; it does not
implement authorization, secret retrieval, artifact access, or job policy a
second time.  Callers execute those existing boundaries and submit only the
bounded result envelope defined here.
"""

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import re
from secrets import token_hex

from .authorization import require_context
from .sources import IntakeError


MANIFEST_FORMAT = "rbi-security-acceptance-v1"
CONTROL_CATEGORIES = frozenset({
    "authentication", "grants", "links", "objects", "exports", "jobs",
    "secrets", "cross_tenant", "audit",
})
EVIDENCE_MODES = frozenset({"deterministic_local", "staging_provider", "combined"})
EVIDENCE_SOURCES = frozenset({"deterministic_local", "staging_provider"})
OUTCOMES = frozenset({"passed", "denied", "failed", "incomplete"})
EXPECTED_OUTCOMES = frozenset({"passed", "denied"})
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
WORKSPACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
HEX64 = re.compile(r"[a-f0-9]{64}\Z")
FORBIDDEN_KEYS = frozenset({
    "body_text", "source_text", "quote", "excerpt", "document", "prd", "raw",
    "token", "password", "secret", "credential", "request_body", "provider_response",
})
FORBIDDEN_TEXT_MARKERS = (
    "body_text", "source_text", "document text", "quote", "excerpt", "request body",
    "provider response", "password", "token", "secret", "credential",
)


class SecurityAcceptanceError(IntakeError):
    """A manifest or evidence envelope cannot be accepted safely."""

    def __init__(self, message, code="security_acceptance_invalid"):
        self.code = code
        super().__init__(message, code)


def _safe_code(value, field, optional=False):
    if optional and value in (None, ""):
        return None
    if not isinstance(value, str) or not CODE.fullmatch(value):
        raise SecurityAcceptanceError(f"The security {field} is invalid.")
    return value


def _safe_text(value, field, maximum=256, optional=False):
    if optional and value in (None, ""):
        return None
    if (not isinstance(value, str) or not value or len(value) > maximum
            or any(ord(char) < 32 for char in value)
            or any(marker in value.casefold() for marker in FORBIDDEN_TEXT_MARKERS)):
        raise SecurityAcceptanceError(f"The security {field} is invalid.")
    return value


def _positive_int(value, field, optional=False):
    if optional and value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 2**63 - 1:
        raise SecurityAcceptanceError(f"The security {field} is invalid.")
    return value


def _contains_forbidden(value):
    if isinstance(value, dict):
        return any(key.casefold() in FORBIDDEN_KEYS or _contains_forbidden(item)
                   for key, item in value.items())
    if isinstance(value, list):
        return any(_contains_forbidden(item) for item in value)
    return False


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _timestamp(value):
    if not isinstance(value, str) or len(value) > 64:
        raise SecurityAcceptanceError("The security timestamp is invalid.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise SecurityAcceptanceError("The security timestamp is invalid.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def validate_manifest(manifest, workspace_key=None):
    """Validate and normalize a pinned, bounded security control manifest."""
    if not isinstance(manifest, dict) or _contains_forbidden(manifest):
        raise SecurityAcceptanceError("The security manifest is invalid.")
    allowed = {"format", "manifest_id", "version", "evidence_mode", "scope", "controls"}
    if set(manifest) - allowed:
        raise SecurityAcceptanceError("The security manifest contains unsupported fields.")
    if manifest.get("format", MANIFEST_FORMAT) != MANIFEST_FORMAT:
        raise SecurityAcceptanceError("The security manifest format is unsupported.", "security_format")
    manifest_id = _safe_code(manifest.get("manifest_id"), "manifest identifier")
    version = _positive_int(manifest.get("version"), "manifest version")
    evidence_mode = manifest.get("evidence_mode")
    if evidence_mode not in EVIDENCE_MODES:
        raise SecurityAcceptanceError("The security evidence mode is invalid.", "evidence_mode_invalid")
    scope = manifest.get("scope", {})
    if not isinstance(scope, dict) or _contains_forbidden(scope):
        raise SecurityAcceptanceError("The security scope is invalid.")
    if set(scope) - {"workspace_key", "entities", "revision", "source_revision"}:
        raise SecurityAcceptanceError("The security scope contains unsupported fields.")
    declared_workspace = scope.get("workspace_key")
    if declared_workspace is not None and (not isinstance(declared_workspace, str)
                                           or not WORKSPACE.fullmatch(declared_workspace)):
        raise SecurityAcceptanceError("The security workspace scope is invalid.")
    if workspace_key is not None and declared_workspace not in (None, workspace_key):
        raise SecurityAcceptanceError("The security workspace scope does not match.", "scope_denied")
    entities = scope.get("entities")
    if entities is not None:
        if (not isinstance(entities, list) or not entities or len(entities) > 100
                or any(not isinstance(entity, str) or not entity or len(entity) > 300
                       or any(ord(char) < 32 for char in entity) for entity in entities)
                or len(set(entities)) != len(entities)):
            raise SecurityAcceptanceError("The security entity scope is invalid.")
        entities = sorted(entities)
    normalized_scope = {"workspace_key": declared_workspace or workspace_key, "entities": entities,
                        "revision": _positive_int(scope.get("revision"), "scope revision", optional=True),
                        "source_revision": _safe_code(scope.get("source_revision"), "source revision", optional=True)}
    controls = manifest.get("controls")
    if not isinstance(controls, list) or not 1 <= len(controls) <= 200:
        raise SecurityAcceptanceError("The security manifest must contain between one and two hundred controls.")
    normalized_controls = []
    seen = set()
    for control in controls:
        if not isinstance(control, dict) or _contains_forbidden(control):
            raise SecurityAcceptanceError("A security control is invalid.")
        allowed_control = {"test_id", "control_code", "category", "mandatory", "expected_outcome",
                           "evidence_source", "owner", "next_action"}
        if set(control) - allowed_control:
            raise SecurityAcceptanceError("A security control contains unsupported fields.")
        test_id = _safe_code(control.get("test_id"), "test identifier")
        control_code = _safe_code(control.get("control_code"), "control code")
        key = (test_id, control_code)
        if key in seen:
            raise SecurityAcceptanceError("Security controls must be unique.", "security_conflict")
        seen.add(key)
        category = control.get("category")
        if category not in CONTROL_CATEGORIES:
            raise SecurityAcceptanceError("A security control category is invalid.")
        expected = control.get("expected_outcome")
        if expected not in EXPECTED_OUTCOMES:
            raise SecurityAcceptanceError("A security expected outcome is invalid.")
        evidence_source = control.get("evidence_source", "deterministic_local")
        if evidence_source not in EVIDENCE_SOURCES:
            raise SecurityAcceptanceError("A security evidence source is invalid.")
        if evidence_mode == "deterministic_local" and evidence_source != "deterministic_local":
            raise SecurityAcceptanceError("Provider evidence is not allowed in deterministic local mode.", "evidence_mode_mismatch")
        if evidence_mode == "staging_provider" and evidence_source != "staging_provider":
            raise SecurityAcceptanceError("Local evidence is not allowed in staging provider mode.", "evidence_mode_mismatch")
        mandatory = control.get("mandatory", True)
        if not isinstance(mandatory, bool):
            raise SecurityAcceptanceError("A security mandatory flag is invalid.")
        normalized_controls.append({
            "test_id": test_id, "control_code": control_code, "category": category,
            "mandatory": mandatory, "expected_outcome": expected,
            "evidence_source": evidence_source,
            "owner": _safe_text(control.get("owner", "Security owner"), "control owner"),
            "next_action": _safe_text(control.get("next_action", "Investigate and remediate."), "next action", 512),
        })
    if CONTROL_CATEGORIES - {item["category"] for item in normalized_controls}:
        raise SecurityAcceptanceError("The security manifest does not cover every required control category.", "coverage_incomplete")
    if evidence_mode == "combined" and {item["evidence_source"] for item in normalized_controls} != EVIDENCE_SOURCES:
        raise SecurityAcceptanceError("Combined evidence must declare local and provider controls.", "evidence_mode_incomplete")
    return {"format": MANIFEST_FORMAT, "manifest_id": manifest_id, "version": version,
            "evidence_mode": evidence_mode, "scope": normalized_scope, "controls": normalized_controls}


def _control_fingerprint(manifest_id, version, control):
    return hashlib.sha256(_canonical({"manifest_id": manifest_id, "version": version, "control": control}).encode()).hexdigest()


def validate_result(result, control, workspace_key, provider_envelope=None, expected_actor=None):
    """Validate one safe result against its manifest control."""
    if not isinstance(result, dict) or _contains_forbidden(result):
        raise SecurityAcceptanceError("The security result is invalid.")
    allowed = {"test_id", "control_code", "outcome", "evidence_source", "correlation_id", "actor_ref",
               "workspace_key", "timestamp", "audit_code", "audit_recorded", "disclosed", "owner", "next_action"}
    if set(result) - allowed:
        raise SecurityAcceptanceError("The security result contains unsupported fields.")
    if result.get("test_id") != control["test_id"] or result.get("control_code") != control["control_code"]:
        raise SecurityAcceptanceError("The security result does not match its control.", "result_conflict")
    outcome = result.get("outcome")
    if outcome not in OUTCOMES:
        raise SecurityAcceptanceError("The security result outcome is invalid.")
    evidence_source = result.get("evidence_source")
    if evidence_source != control["evidence_source"]:
        raise SecurityAcceptanceError("The security result evidence source is unlabelled or mismatched.", "evidence_unlabelled")
    if result.get("workspace_key") != workspace_key:
        raise SecurityAcceptanceError("The security result workspace scope is invalid.", "scope_denied")
    correlation_id = _safe_code(result.get("correlation_id"), "correlation identifier")
    actor_ref = _safe_text(result.get("actor_ref"), "actor reference")
    if expected_actor is not None and actor_ref != expected_actor:
        raise SecurityAcceptanceError("The security result actor does not match the authenticated actor.", "actor_mismatch")
    timestamp = _timestamp(result.get("timestamp"))
    audit_code = _safe_code(result.get("audit_code"), "audit code", optional=True)
    audit_recorded = result.get("audit_recorded")
    disclosed = result.get("disclosed")
    if not isinstance(audit_recorded, bool) or not isinstance(disclosed, bool):
        raise SecurityAcceptanceError("The security audit flags are invalid.")
    if disclosed:
        raise SecurityAcceptanceError("A security result disclosed protected data.", "security_disclosure")
    if outcome == "denied" and (not audit_recorded or not audit_code):
        raise SecurityAcceptanceError("A denied control requires safe audit evidence.", "audit_evidence_missing")
    if outcome == control["expected_outcome"] and outcome == "denied" and not audit_recorded:
        raise SecurityAcceptanceError("A denied control requires safe audit evidence.", "audit_evidence_missing")
    if evidence_source == "staging_provider":
        if not isinstance(provider_envelope, dict) or provider_envelope.get("validated") is not True:
            raise SecurityAcceptanceError("Provider evidence must be validated and labelled.", "provider_evidence_unvalidated")
    normalized = {
        "test_id": control["test_id"], "control_code": control["control_code"],
        "outcome": outcome, "evidence_source": evidence_source, "correlation_id": correlation_id,
        "actor_ref": actor_ref, "workspace_key": workspace_key, "timestamp": timestamp,
        "audit_code": audit_code, "audit_recorded": audit_recorded, "disclosed": disclosed,
        "owner": _safe_text(result.get("owner", control["owner"]), "result owner"),
        "next_action": _safe_text(result.get("next_action", control["next_action"]), "result next action", 512),
    }
    if evidence_source == "staging_provider":
        normalized["provider_evidence_id"] = provider_envelope["evidence_id"]
        normalized["provider_operator_ref"] = provider_envelope["operator_ref"]
        normalized["provider_issued_at"] = provider_envelope["issued_at"]
    return normalized


def _validated_provider_envelope(value):
    if value is None:
        return None
    if not isinstance(value, dict) or _contains_forbidden(value):
        raise SecurityAcceptanceError("Provider evidence envelope is invalid.", "provider_evidence_invalid")
    if set(value) != {"validated", "evidence_id", "operator_ref", "issued_at", "signature"}:
        raise SecurityAcceptanceError("Provider evidence envelope is invalid.", "provider_evidence_invalid")
    if value.get("validated") is not True:
        raise SecurityAcceptanceError("Provider evidence is not validated.", "provider_evidence_unvalidated")
    _safe_code(value.get("evidence_id"), "provider evidence identifier")
    _safe_text(value.get("operator_ref"), "provider operator reference")
    _timestamp(value.get("issued_at"))
    if not isinstance(value.get("signature"), str) or not HEX64.fullmatch(value["signature"]):
        raise SecurityAcceptanceError("Provider evidence signature is invalid.", "provider_evidence_invalid")
    return {"validated": True, "evidence_id": value["evidence_id"], "operator_ref": value["operator_ref"],
            "issued_at": _timestamp(value["issued_at"]), "signature": value["signature"]}


class SecurityAcceptanceService:
    """Workspace-owned security manifests, immutable results, and blockers."""

    def __init__(self, store):
        self.store = store
        self.workspace_key = store.workspace_key

    def _write_context(self, context):
        return require_context(context, self.store, roles={"compliance", "product"})

    def _read_context(self, context):
        return require_context(context, self.store, roles={"analyst", "compliance", "product", "audit"})

    @staticmethod
    def _enforce_scope(current, normalized):
        scope = normalized["scope"]
        entities = scope.get("entities") or []
        if current.entities is not None and not entities:
            raise SecurityAcceptanceError("The security entity scope is broader than the authorized grant.", "scope_denied")
        if any(not current.permits(entity) for entity in entities):
            raise SecurityAcceptanceError("The security entity scope is not authorized.", "scope_denied")
        if current.entity is not None and entities and current.entity not in entities:
            raise SecurityAcceptanceError("The security entity scope is not authorized.", "scope_denied")

    def register(self, manifest, actor, context=None, request_id=None):
        current = self._write_context(context)
        normalized = validate_manifest(manifest, self.workspace_key)
        self._enforce_scope(current, normalized)
        request_id = request_id if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id) else token_hex(16)
        encoded = _canonical(normalized)
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        scope = _canonical(normalized["scope"])
        with closing(self.store.connect()) as db, db:
            duplicate = db.execute(
                "SELECT version FROM security_acceptance_manifest WHERE workspace_key=? AND manifest_id=? AND digest=?",
                (self.workspace_key, normalized["manifest_id"], digest),
            ).fetchone()
            if duplicate and duplicate["version"] != normalized["version"]:
                raise SecurityAcceptanceError("The security manifest content is already registered at another version.", "security_conflict")
            row = db.execute(
                "SELECT * FROM security_acceptance_manifest WHERE workspace_key=? AND manifest_id=? AND version=?",
                (self.workspace_key, normalized["manifest_id"], normalized["version"]),
            ).fetchone()
            if row:
                if row["digest"] != digest:
                    raise SecurityAcceptanceError("The security manifest version is already bound to different inputs.", "security_conflict")
                return self._manifest_result(row, reused=True)
            db.execute(
                """INSERT INTO security_acceptance_manifest
                   (manifest_id, workspace_key, version, digest, evidence_mode, scope, manifest, actor_ref, request_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (normalized["manifest_id"], self.workspace_key, normalized["version"], digest,
                 normalized["evidence_mode"], scope, encoded, current.identity_ref if current else actor, request_id),
            )
            row = db.execute(
                "SELECT * FROM security_acceptance_manifest WHERE workspace_key=? AND manifest_id=? AND version=?",
                (self.workspace_key, normalized["manifest_id"], normalized["version"]),
            ).fetchone()
        return self._manifest_result(row, reused=False)

    @staticmethod
    def _manifest_result(row, reused=False):
        return {"manifest_id": row["manifest_id"], "version": row["version"], "digest": row["digest"],
                "evidence_mode": row["evidence_mode"], "scope": json.loads(row["scope"]),
                "created_at": row["created_at"], "reused": reused}

    def manifests(self, context=None):
        current = self._read_context(context)
        with closing(self.store.connect()) as db:
            rows = [dict(row) for row in db.execute(
                "SELECT manifest_id, version, digest, evidence_mode, scope, actor_ref, request_id, created_at "
                "FROM security_acceptance_manifest WHERE workspace_key=? ORDER BY created_at DESC, version DESC",
                (self.workspace_key,),
            )]
        visible = []
        for row in rows:
            try:
                scope = json.loads(row.get("scope", "{}"))
            except (TypeError, ValueError, UnicodeError):
                continue
            entities = scope.get("entities") if isinstance(scope, dict) else None
            if current.entities is not None and (not entities or any(not current.permits(entity) for entity in entities)):
                continue
            visible.append(row)
        return visible

    def _manifest_row(self, db, manifest_id=None, version=None):
        if manifest_id is None:
            return db.execute(
                "SELECT * FROM security_acceptance_manifest WHERE workspace_key=? ORDER BY created_at DESC, version DESC LIMIT 1",
                (self.workspace_key,),
            ).fetchone()
        if version is None:
            return db.execute(
                "SELECT * FROM security_acceptance_manifest WHERE workspace_key=? AND manifest_id=? ORDER BY version DESC LIMIT 1",
                (self.workspace_key, manifest_id),
            ).fetchone()
        return db.execute(
            "SELECT * FROM security_acceptance_manifest WHERE workspace_key=? AND manifest_id=? AND version=?",
            (self.workspace_key, manifest_id, version),
        ).fetchone()

    def run(self, manifest, actor, context=None, results=None, provider_evidence=None, request_id=None):
        current = self._write_context(context)
        normalized = validate_manifest(manifest, self.workspace_key)
        self._enforce_scope(current, normalized)
        provider_envelope = _validated_provider_envelope(provider_evidence)
        self.register(normalized, actor, context=current, request_id=request_id)
        result_by_key = {}
        if results is not None and (not isinstance(results, list) or any(not isinstance(item, dict) for item in results)):
            raise SecurityAcceptanceError("The security results must be a list of objects.")
        for result in results or []:
            control = next((item for item in normalized["controls"]
                            if item["test_id"] == result.get("test_id")
                            and item["control_code"] == result.get("control_code")), None)
            if control is None:
                raise SecurityAcceptanceError("The security result names an undeclared control.", "result_conflict")
            if (control["evidence_source"] == "staging_provider"
                    and provider_envelope is None):
                raise SecurityAcceptanceError("Provider evidence must be validated and labelled.", "provider_evidence_unvalidated")
            safe_result = validate_result(result, control, self.workspace_key, provider_envelope,
                                          expected_actor=current.identity_ref)
            key = (safe_result["test_id"], safe_result["control_code"])
            if key in result_by_key:
                raise SecurityAcceptanceError("Security results must be unique.", "result_conflict")
            result_by_key[key] = safe_result
        with closing(self.store.connect()) as db, db:
            manifest_row = self._manifest_row(db, normalized["manifest_id"], normalized["version"])
            for control in normalized["controls"]:
                key = (control["test_id"], control["control_code"])
                safe_result = result_by_key.get(key)
                if safe_result is None:
                    safe_result = {
                        "test_id": control["test_id"], "control_code": control["control_code"],
                        "outcome": "incomplete", "evidence_source": control["evidence_source"],
                        "correlation_id": request_id if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id) else token_hex(16),
                        "actor_ref": current.identity_ref if current else actor, "workspace_key": self.workspace_key,
                        "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                        "audit_code": None, "audit_recorded": False, "disclosed": False,
                        "owner": control["owner"], "next_action": control["next_action"],
                    }
                fingerprint = hashlib.sha256(_canonical(safe_result).encode()).hexdigest()
                existing = db.execute(
                    "SELECT * FROM security_acceptance_result WHERE workspace_key=? AND manifest_id=? AND manifest_version=? AND test_id=? AND control_code=?",
                    (self.workspace_key, normalized["manifest_id"], normalized["version"], safe_result["test_id"], safe_result["control_code"]),
                ).fetchone()
                if existing:
                    if existing["result_fingerprint"] != fingerprint:
                        raise SecurityAcceptanceError("The repeated security result conflicts with immutable history.", "security_conflict")
                    continue
                db.execute(
                    """INSERT INTO security_acceptance_result
                       (result_id, manifest_id, manifest_version, workspace_key, test_id, control_code, category,
                        mandatory, expected_outcome, outcome, evidence_source, correlation_id, actor_ref,
                        timestamp, audit_code, audit_recorded, disclosed, owner, next_action, result_fingerprint, result)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    ("sacc_" + hashlib.sha256((self.workspace_key + normalized["manifest_id"] + str(normalized["version"])
                                               + safe_result["test_id"] + safe_result["control_code"]).encode()).hexdigest()[:32],
                     normalized["manifest_id"], normalized["version"], self.workspace_key,
                     safe_result["test_id"], safe_result["control_code"], control["category"], int(control["mandatory"]),
                     control["expected_outcome"], safe_result["outcome"], safe_result["evidence_source"],
                     safe_result["correlation_id"], safe_result["actor_ref"], safe_result["timestamp"],
                     safe_result["audit_code"], int(safe_result["audit_recorded"]), int(safe_result["disclosed"]),
                     safe_result["owner"], safe_result["next_action"], fingerprint, _canonical(safe_result)),
                )
            rows = db.execute(
                "SELECT * FROM security_acceptance_result WHERE workspace_key=? AND manifest_id=? AND manifest_version=? ORDER BY id",
                (self.workspace_key, normalized["manifest_id"], normalized["version"]),
            ).fetchall()
        return self._checklist_from_rows(manifest_row, rows, provider_envelope)

    def results(self, manifest_id=None, version=None, context=None):
        self._read_context(context)
        with closing(self.store.connect()) as db:
            row = self._manifest_row(db, manifest_id, version)
            if not row:
                return []
            return [self._result_dict(item) for item in db.execute(
                "SELECT * FROM security_acceptance_result WHERE workspace_key=? AND manifest_id=? AND manifest_version=? ORDER BY id",
                (self.workspace_key, row["manifest_id"], row["version"]),
            )]

    @staticmethod
    def _result_dict(row):
        try:
            safe_result = json.loads(row["result"])
        except (TypeError, ValueError, UnicodeError):
            safe_result = {"test_id": row["test_id"], "control_code": row["control_code"], "outcome": "failed"}
        return {"result_id": row["result_id"], "test_id": row["test_id"], "control_code": row["control_code"],
                "category": row["category"], "mandatory": bool(row["mandatory"]),
                "expected_outcome": row["expected_outcome"], "outcome": row["outcome"],
                "evidence_source": row["evidence_source"], "correlation_id": row["correlation_id"],
                "actor_ref": row["actor_ref"], "timestamp": row["timestamp"], "audit_code": row["audit_code"],
                "audit_recorded": bool(row["audit_recorded"]), "disclosed": bool(row["disclosed"]),
                "owner": row["owner"], "next_action": row["next_action"],
                "result": safe_result, "created_at": row["created_at"]}

    def checklist(self, manifest_id=None, version=None, context=None):
        current = self._read_context(context)
        with closing(self.store.connect()) as db:
            row = self._manifest_row(db, manifest_id, version)
            if not row:
                return self._empty_checklist()
            try:
                normalized = validate_manifest(json.loads(row["manifest"]), self.workspace_key)
            except (TypeError, ValueError, UnicodeError, SecurityAcceptanceError):
                return self._empty_checklist("security_manifest_malformed")
            entities = normalized["scope"].get("entities") or []
            if current.entities is not None and (not entities or any(not current.permits(entity) for entity in entities)):
                return self._empty_checklist("security_scope_unavailable")
            rows = db.execute(
                "SELECT * FROM security_acceptance_result WHERE workspace_key=? AND manifest_id=? AND manifest_version=? ORDER BY id",
                (self.workspace_key, row["manifest_id"], row["version"]),
            ).fetchall()
        return self._checklist_from_rows(row, rows, None, normalized=normalized)

    @staticmethod
    def _empty_checklist(blocker="security_manifest_unavailable"):
        return {"status": "incomplete", "manifest": None, "evidence_mode": None, "scope": None,
                "control_count": 0, "mandatory_count": 0, "passed": 0, "failed": 0, "incomplete": 0,
                "denied": 0, "local_count": 0, "provider_count": 0, "blockers": [blocker], "results": []}

    def _checklist_from_rows(self, manifest_row, rows, provider_envelope=None, normalized=None):
        if normalized is None:
            try:
                normalized = validate_manifest(json.loads(manifest_row["manifest"]), self.workspace_key)
            except (TypeError, ValueError, UnicodeError, SecurityAcceptanceError):
                return self._empty_checklist("security_manifest_malformed")
        controls = {(item["test_id"], item["control_code"]): item for item in normalized["controls"]}
        result_dicts = [self._result_dict(row) for row in rows]
        by_key = {(item["test_id"], item["control_code"]): item for item in result_dicts}
        blockers = []
        for key, control in controls.items():
            item = by_key.get(key)
            if item is None:
                if control["mandatory"]:
                    blockers.append({"control_code": control["control_code"], "test_id": control["test_id"],
                                     "owner": control["owner"], "next_action": control["next_action"], "code": "result_missing"})
                continue
            if item["evidence_source"] != control["evidence_source"]:
                if control["mandatory"]:
                    blockers.append({"control_code": control["control_code"], "test_id": control["test_id"],
                                     "owner": item["owner"], "next_action": item["next_action"], "code": "evidence_unlabelled"})
            if item["disclosed"] and control["mandatory"]:
                blockers.append({"control_code": control["control_code"], "test_id": control["test_id"],
                                 "owner": item["owner"], "next_action": item["next_action"], "code": "security_disclosure"})
            if item["outcome"] == "incomplete" and control["mandatory"]:
                blockers.append({"control_code": control["control_code"], "test_id": control["test_id"],
                                 "owner": item["owner"], "next_action": item["next_action"], "code": "result_incomplete"})
            if (control["mandatory"] and item["outcome"] != "incomplete"
                    and item["outcome"] != control["expected_outcome"]):
                blockers.append({"control_code": control["control_code"], "test_id": control["test_id"],
                                 "owner": item["owner"], "next_action": item["next_action"], "code": "mandatory_result_mismatch"})
            if (control["expected_outcome"] == "denied" and item["outcome"] == "denied"
                    and control["mandatory"]
                    and (not item["audit_recorded"] or not item["audit_code"])):
                blockers.append({"control_code": control["control_code"], "test_id": control["test_id"],
                                 "owner": item["owner"], "next_action": item["next_action"], "code": "audit_evidence_missing"})
        result_status = {"passed": 0, "failed": 0, "incomplete": 0, "denied": 0}
        for item in result_dicts:
            result_status[item["outcome"]] = result_status.get(item["outcome"], 0) + 1
        mandatory_count = sum(item["mandatory"] for item in normalized["controls"])
        local_count = sum(item["evidence_source"] == "deterministic_local" for item in normalized["controls"])
        provider_count = sum(item["evidence_source"] == "staging_provider" for item in normalized["controls"])
        failure_codes = {"mandatory_result_mismatch", "security_disclosure", "evidence_unlabelled", "audit_evidence_missing"}
        mandatory_keys = {key for key, control in controls.items() if control["mandatory"]}
        mandatory_complete = all(key in by_key and by_key[key]["outcome"] != "incomplete" for key in mandatory_keys)
        mandatory_failed = any(key in mandatory_keys and by_key[key]["outcome"] == "failed" for key in by_key)
        has_failure = bool(mandatory_failed or any(item.get("code") in failure_codes for item in blockers))
        status = ("ready" if mandatory_complete and not blockers
                  else "blocked" if has_failure else "incomplete")
        return {"status": status,
                "manifest": {"manifest_id": manifest_row["manifest_id"], "version": manifest_row["version"],
                             "digest": manifest_row["digest"], "created_at": manifest_row["created_at"]},
                "evidence_mode": normalized["evidence_mode"], "scope": normalized["scope"],
                "control_count": len(controls), "mandatory_count": mandatory_count,
                "passed": result_status["passed"], "failed": result_status["failed"],
                "incomplete": result_status["incomplete"], "denied": result_status["denied"],
                "local_count": local_count, "provider_count": provider_count,
                "blockers": blockers, "results": result_dicts}

    def reconcile(self, manifest_id=None, version=None, context=None):
        """Re-read immutable results and recompute the fail-closed aggregate."""
        return self.checklist(manifest_id=manifest_id, version=version, context=context)


def run_security_acceptance(store, manifest, actor, context=None, results=None, provider_evidence=None, request_id=None):
    return SecurityAcceptanceService(store).run(
        manifest, actor, context=context, results=results,
        provider_evidence=provider_evidence, request_id=request_id,
    )
