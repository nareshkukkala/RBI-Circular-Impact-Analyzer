"""Immutable, record-only controlled-pilot release decisions.

This module is deliberately a release-evidence boundary.  It records an
operator decision and the actions required around it; it never changes
production resources, stops a provider, or calls an external system.
"""

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import re
from secrets import token_hex

from .authorization import require_context
from .sources import IntakeError


FORMAT = "rbi-controlled-pilot-release-v1"
DECISION_STATES = frozenset({"prepared", "approved", "rejected", "rolled_back", "withdrawn"})
ATTESTATION_ROLES = ("compliance", "product", "operations")
WRITE_ROLES = frozenset(ATTESTATION_ROLES)
READ_ROLES = frozenset({"analyst", "compliance", "product", "operations", "audit"})
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
TEXT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/#() ,+'-]{0,2047}\Z")
ID = re.compile(r"(?:prel|patt|pex)_[a-f0-9]{32}\Z")
REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
HEX64 = re.compile(r"[a-f0-9]{64}\Z")
FORBIDDEN_KEYS = frozenset({
    "body_text", "source_text", "document", "prompt", "request_body",
    "provider_payload", "provider_response", "credential", "password", "token",
})


class PilotReleaseError(IntakeError):
    """A release decision, attestation, or exception cannot be accepted."""

    def __init__(self, message="The pilot release decision is unavailable.", code="release_invalid"):
        self.code = code
        super().__init__(message, code)


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _created_at():
    return _now().isoformat().replace("+00:00", "Z")


def _timestamp(value):
    if not isinstance(value, str) or not value or len(value) > 64:
        raise PilotReleaseError("The timestamp is invalid.", "release_invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        raise PilotReleaseError("The timestamp is invalid.", "release_invalid") from None
    if parsed.tzinfo is None:
        raise PilotReleaseError("The timestamp must include a timezone.", "release_invalid")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_text(value, field, maximum=2048, pattern=TEXT):
    if (not isinstance(value, str) or not value or len(value) > maximum
            or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value)):
        raise PilotReleaseError(f"The release {field} is invalid.", "release_invalid")
    if pattern is not None and not pattern.fullmatch(value):
        raise PilotReleaseError(f"The release {field} is invalid.", "release_invalid")
    return value


def _safe_code(value, field):
    if not isinstance(value, str) or not CODE.fullmatch(value):
        raise PilotReleaseError(f"The release {field} is invalid.", "release_invalid")
    return value


def _contains_forbidden(value):
    if isinstance(value, dict):
        return any(str(key).casefold() in FORBIDDEN_KEYS or _contains_forbidden(item)
                   for key, item in value.items())
    if isinstance(value, list):
        return any(_contains_forbidden(item) for item in value)
    if isinstance(value, str):
        lowered = value.casefold()
        return any(marker in lowered for marker in (
            "-----begin ", "authorization: bearer", "request body", "request payload", "request text",
            "provider payload", "provider response", "provider request", "password", "token", "secret",
            "credential", "prompt:", "document:",
        ))
    return False


def _bounded_json(value, field, maximum=300000):
    if _contains_forbidden(value):
        raise PilotReleaseError(f"The release {field} contains protected content.", "release_redacted")
    try:
        encoded = _canonical(value)
    except (TypeError, ValueError, UnicodeError) as exc:
        raise PilotReleaseError(f"The release {field} is invalid.", "release_invalid") from exc
    if len(encoded) > maximum:
        raise PilotReleaseError(f"The release {field} is too large.", "release_too_large")
    return encoded


def _list_of_safe_items(value, field, maximum=64):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > maximum:
        raise PilotReleaseError(f"The release {field} is invalid.", "release_invalid")
    normalized = []
    for item in value:
        if isinstance(item, str):
            normalized.append({"code": _safe_code(item, field)})
        elif isinstance(item, dict):
            if not item or set(item) - {"code", "description", "owner", "treatment", "reference", "id"}:
                raise PilotReleaseError(f"The release {field} is invalid.", "release_invalid")
            row = {}
            for key, item_value in item.items():
                if key in {"code", "id"}:
                    row[key] = _safe_code(item_value, field)
                else:
                    row[key] = _safe_text(item_value, field, 2048)
            normalized.append(row)
        else:
            raise PilotReleaseError(f"The release {field} is invalid.", "release_invalid")
    return normalized


def _scope(value, workspace_key):
    if not isinstance(value, dict) or set(value) - {"workspace_key", "entities", "environment"}:
        raise PilotReleaseError("The release scope is invalid.", "scope_invalid")
    if value.get("workspace_key") != workspace_key:
        raise PilotReleaseError("The release scope is not owned by this workspace.", "scope_denied")
    entities = value.get("entities")
    if entities is not None:
        if not isinstance(entities, list) or not entities or len(entities) > 128:
            raise PilotReleaseError("The release entity scope is invalid.", "scope_invalid")
        if any(not isinstance(entity, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,127}\Z", entity)
               for entity in entities):
            raise PilotReleaseError("The release entity scope is invalid.", "scope_invalid")
        entities = list(dict.fromkeys(entities))
    environment = value.get("environment", "staging")
    _safe_code(environment, "environment")
    return {"workspace_key": workspace_key, "entities": entities, "environment": environment}


def _evidence_references(value):
    if not isinstance(value, list) or not value or len(value) > 128:
        raise PilotReleaseError("Evidence references are required and bounded.", "evidence_missing")
    normalized = []
    for item in value:
        if isinstance(item, str):
            normalized.append({"id": _safe_code(item, "evidence reference")})
        elif isinstance(item, dict) and item.get("id") and set(item) <= {"id", "kind", "source", "label"}:
            normalized.append({
                key: _safe_code(item_value, "evidence reference") if key in {"id", "kind"}
                else _safe_text(item_value, "evidence reference", 512)
                for key, item_value in item.items()
            })
        else:
            raise PilotReleaseError("Evidence references are invalid.", "evidence_invalid")
    return normalized


def _check_status(section, field):
    if not isinstance(section, dict):
        return [f"{field}_missing"]
    blockers = section.get("blockers") or []
    if not isinstance(blockers, list):
        return [f"{field}_malformed"]
    codes = []
    for blocker in blockers:
        code = blocker.get("code") if isinstance(blocker, dict) else blocker
        if isinstance(code, str) and CODE.fullmatch(code):
            codes.append(code)
        else:
            codes.append(f"{field}_malformed")
    if section.get("status") != "ready" and not codes:
        codes.append(f"{field}_{section.get('status', 'incomplete')}")
    return list(dict.fromkeys(codes))


def validate_checklist(checklist, workspace_key):
    """Normalize a full release checklist and return safe blocker codes."""
    if not isinstance(checklist, dict) or _contains_forbidden(checklist):
        raise PilotReleaseError("The checklist snapshot is invalid or contains protected content.", "checklist_invalid")
    _bounded_json(checklist, "checklist")
    if checklist.get("workspace_key") not in (None, workspace_key):
        raise PilotReleaseError("The checklist belongs to another workspace.", "scope_denied")
    root_status = checklist.get("status")
    declared_root_blockers = checklist.get("blockers")
    if root_status not in {"ready", "blocked", "incomplete"} or not isinstance(declared_root_blockers, list):
        raise PilotReleaseError("The checklist root status is invalid.", "checklist_invalid")
    if root_status != "ready" and not declared_root_blockers:
        raise PilotReleaseError("A non-ready checklist must declare blockers.", "checklist_invalid")
    explicit_scenario = checklist.get("scenario")
    if explicit_scenario is not None:
        if not isinstance(explicit_scenario, dict) or not (
                explicit_scenario.get("manifest") or explicit_scenario.get("evidence")
                or explicit_scenario.get("scenarios")):
            raise PilotReleaseError("Scenario evidence is required.", "scenario_evidence_missing")
    elif not (isinstance(checklist.get("manifest"), dict) and checklist.get("manifest")
              and isinstance(checklist.get("scenarios"), list) and checklist.get("scenarios")):
        raise PilotReleaseError("Scenario manifest and evidence are required.", "scenario_evidence_missing")
    normalized = dict(checklist)
    blockers = []
    if isinstance(checklist.get("scenario"), dict):
        scenario = checklist["scenario"]
    else:
        declared = checklist.get("blockers") or []
        scenario = {
            "status": checklist.get("scenario_status", "blocked" if any(
                isinstance(code, str) and code.startswith("scenario_") for code in declared
            ) else "ready"),
            "blockers": [code for code in declared if isinstance(code, str) and code.startswith("scenario_")],
        }
    blockers.extend(_check_status(scenario, "scenario"))
    blockers.extend(_check_status(checklist.get("security"), "security"))
    blockers.extend(_check_status(checklist.get("recovery_performance"), "recovery_performance"))
    blockers.extend(_check_status(checklist.get("integration"), "integration"))
    blockers.extend(_check_status(checklist.get("audit"), "audit"))
    declared = checklist.get("blockers") or []
    if isinstance(declared, list):
        blockers.extend(code for code in declared if isinstance(code, str) and CODE.fullmatch(code))
    else:
        blockers.append("checklist_malformed")
    normalized["format"] = FORMAT
    normalized["workspace_key"] = workspace_key
    normalized["blockers"] = list(dict.fromkeys(blockers))
    normalized["fingerprint"] = hashlib.sha256(_canonical({
        key: value for key, value in normalized.items() if key != "fingerprint"
    }).encode()).hexdigest()
    return normalized


def validate_exception(value, workspace_key, owner_ref=None, owner_role=None):
    if not isinstance(value, dict):
        raise PilotReleaseError("The release exception is invalid.", "exception_invalid")
    allowed = {"exception_id", "blocker_code", "owner_ref", "owner_role", "rationale",
               "compensating_control", "risk_treatment", "expires_at", "rollback_criteria",
               "correlation_id"}
    if set(value) - allowed:
        raise PilotReleaseError("The release exception contains unsupported fields.", "exception_invalid")
    blocker = _safe_code(value.get("blocker_code"), "exception blocker")
    owner = value.get("owner_ref", owner_ref)
    role = value.get("owner_role", owner_role)
    _safe_text(owner, "exception owner", 256, None)
    if role not in WRITE_ROLES:
        raise PilotReleaseError("The release exception owner role is invalid.", "exception_invalid")
    if owner_ref is not None and owner != owner_ref:
        raise PilotReleaseError("Only the authenticated owner may record an exception.", "exception_owner_denied")
    if owner_role is not None and role != owner_role:
        raise PilotReleaseError("The release exception role is invalid.", "exception_role_denied")
    expires = _timestamp(value.get("expires_at"))
    if datetime.fromisoformat(expires.replace("Z", "+00:00")) <= _now():
        raise PilotReleaseError("The release exception is expired.", "exception_expired")
    normalized = {
        "exception_id": value.get("exception_id"),
        "blocker_code": blocker,
        "owner_ref": owner,
        "owner_role": role,
        "rationale": _safe_text(value.get("rationale"), "exception rationale"),
        "compensating_control": _safe_text(value.get("compensating_control"), "compensating control"),
        "risk_treatment": _safe_text(value.get("risk_treatment"), "risk treatment"),
        "expires_at": expires,
        "rollback_criteria": _safe_text(value.get("rollback_criteria"), "rollback criteria"),
        "correlation_id": _safe_code(value.get("correlation_id"), "correlation ID"),
    }
    expected_exception_id = "pex_" + hashlib.sha256(_canonical({
        key: normalized[key] for key in (
            "blocker_code", "owner_ref", "owner_role", "rationale", "compensating_control",
            "risk_treatment", "expires_at", "rollback_criteria", "correlation_id",
        )
    }).encode()).hexdigest()[:32]
    if normalized["exception_id"] is not None and normalized["exception_id"] != expected_exception_id:
        raise PilotReleaseError("The release exception identifier is invalid.", "exception_invalid")
    normalized["exception_id"] = expected_exception_id
    return normalized


class PilotReleaseService:
    """Workspace-scoped immutable pilot decision and exception ledger."""

    def __init__(self, store, clock=None):
        self.store = store
        self.workspace_key = store.workspace_key
        self.clock = clock or _now

    def _write_context(self, context, roles=WRITE_ROLES):
        return require_context(context, self.store, roles=set(roles))

    def _read_context(self, context):
        return require_context(context, self.store, roles=set(READ_ROLES))

    @staticmethod
    def _enforce_scope(current, scope):
        entities = scope.get("entities")
        if current.entities is not None and (entities is None or any(not current.permits(entity) for entity in entities)):
            raise PilotReleaseError("The release scope is broader than the current grant.", "scope_denied")
        if current.entity is not None and (entities is None or current.entity not in entities):
            raise PilotReleaseError("The release scope is not authorized.", "scope_denied")

    def _decision_row(self, db, decision_id, revision=None):
        if revision is None:
            return db.execute(
                "SELECT * FROM pilot_release_decision WHERE workspace_key=? AND decision_id=? ORDER BY revision DESC LIMIT 1",
                (self.workspace_key, decision_id),
            ).fetchone()
        return db.execute(
            "SELECT * FROM pilot_release_decision WHERE workspace_key=? AND decision_id=? AND revision=?",
            (self.workspace_key, decision_id, revision),
        ).fetchone()

    def _visible(self, current, row):
        scope = json.loads(row["scope"])
        self._enforce_scope(current, scope)

    @staticmethod
    def _row_result(db, row, reused=False):
        decision_id = row["decision_id"]
        attestations = [dict(item) for item in db.execute(
            "SELECT attestation_id, role, actor_ref, rationale, fingerprint, correlation_id, request_id, created_at "
            "FROM pilot_release_attestation WHERE workspace_key=? AND decision_id=? ORDER BY id",
            (row["workspace_key"], decision_id),
        )]
        exceptions = [dict(item) for item in db.execute(
            "SELECT exception_id, blocker_code, owner_ref, owner_role, rationale, compensating_control, "
            "risk_treatment, expires_at, rollback_criteria, correlation_id, request_id, created_at "
            "FROM pilot_release_exception WHERE workspace_key=? AND decision_id=? ORDER BY id",
            (row["workspace_key"], decision_id),
        )]
        history = [dict(item) for item in db.execute(
            "SELECT revision, state, actor_ref, actor_role, reason, environment, external_write_stop, "
            "recovery_evidence, correlation_id, request_id, created_at FROM pilot_release_decision "
            "WHERE workspace_key=? AND decision_id=? ORDER BY revision",
            (row["workspace_key"], decision_id),
        )]
        return {
            "format": FORMAT, "decision_id": decision_id, "workspace_key": row["workspace_key"],
            "revision": row["revision"], "state": row["state"], "checklist_fingerprint": row["checklist_fingerprint"],
            "checklist": json.loads(row["checklist"]), "scope": json.loads(row["scope"]),
            "evidence_references": json.loads(row["evidence_references"]), "risks": json.loads(row["risks"]),
            "rollback_criteria": json.loads(row["rollback_criteria"]), "attestations": attestations,
            "exceptions": exceptions, "history": history, "created_at": row["created_at"], "reused": reused,
        }

    def _result_by_id(self, decision_id, context):
        current = self._read_context(context)
        with closing(self.store.connect()) as db:
            row = self._decision_row(db, decision_id)
            if not row:
                raise PilotReleaseError("The release decision is unavailable.", "decision_unavailable")
            self._visible(current, row)
            return self._row_result(db, row)

    def prepare(self, checklist, scope, evidence_references, risks=None, rollback_criteria=None,
                actor="operations", context=None, exceptions=None, request_id=None, correlation_id=None,
                integration_evidence=None, audit_evidence=None):
        current = self._write_context(context)
        if not isinstance(checklist, dict):
            raise PilotReleaseError("The checklist snapshot is invalid.", "checklist_invalid")
        checklist = dict(checklist)
        if integration_evidence is not None and "integration" not in checklist:
            checklist["integration"] = integration_evidence
        if audit_evidence is not None and "audit" not in checklist:
            checklist["audit"] = audit_evidence
        normalized_checklist = validate_checklist(checklist, self.workspace_key)
        normalized_scope = _scope(scope, self.workspace_key)
        self._enforce_scope(current, normalized_scope)
        evidence = _evidence_references(evidence_references)
        normalized_risks = _list_of_safe_items(risks, "risks")
        criteria = rollback_criteria
        if isinstance(criteria, list):
            criteria = _list_of_safe_items(criteria, "rollback criteria")
        else:
            criteria = [{"description": _safe_text(criteria, "rollback criteria")}] if isinstance(criteria, str) else None
        if not criteria:
            raise PilotReleaseError("Rollback criteria are required.", "rollback_criteria_missing")
        _bounded_json(criteria, "rollback criteria", 10000)
        request_id = request_id if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id) else token_hex(16)
        correlation_id = _safe_code(correlation_id or request_id, "correlation ID")
        created_at = _created_at()
        decision_basis = {
            "checklist": normalized_checklist, "scope": normalized_scope, "evidence_references": evidence,
            "risks": normalized_risks, "rollback_criteria": criteria,
        }
        fingerprint = hashlib.sha256(_canonical(decision_basis).encode()).hexdigest()
        decision_id = "prel_" + hashlib.sha256(_canonical({
            "basis": fingerprint, "request_id": request_id,
        }).encode()).hexdigest()[:32]
        exception_values = []
        exception_ids = set()
        exception_blockers = set()
        for value in exceptions or []:
            normalized_exception = validate_exception(value, self.workspace_key, current.identity_ref, current.role)
            exception_id = normalized_exception["exception_id"] or "pex_" + hashlib.sha256(
                _canonical({key: value for key, value in normalized_exception.items() if key != "exception_id"}).encode()
            ).hexdigest()[:32]
            if normalized_exception["blocker_code"] in exception_blockers or exception_id in exception_ids:
                raise PilotReleaseError("The release exception is duplicated.", "exception_conflict")
            existing_exception = self.store.connect()
            try:
                existing = existing_exception.execute(
                    "SELECT decision_id FROM pilot_release_exception WHERE workspace_key=? AND exception_id=?",
                    (self.workspace_key, exception_id),
                ).fetchone()
            finally:
                existing_exception.close()
            if existing:
                raise PilotReleaseError("The release exception identifier is already in use.", "exception_conflict")
            exception_ids.add(exception_id)
            exception_blockers.add(normalized_exception["blocker_code"])
            exception_values.append(normalized_exception)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            duplicate_request = db.execute(
                "SELECT * FROM pilot_release_decision WHERE workspace_key=? AND request_id=? ORDER BY revision LIMIT 1",
                (self.workspace_key, request_id),
            ).fetchone()
            if duplicate_request:
                if duplicate_request["checklist_fingerprint"] != normalized_checklist["fingerprint"]:
                    raise PilotReleaseError("The request is bound to different checklist evidence.", "evidence_conflict")
                return self._row_result(db, self._decision_row(db, duplicate_request["decision_id"]))
            existing = self._decision_row(db, decision_id, 1)
            if existing:
                if existing["checklist_fingerprint"] != normalized_checklist["fingerprint"]:
                    raise PilotReleaseError("The decision is bound to different evidence.", "evidence_conflict")
                return self._row_result(db, existing, reused=True)
            db.execute(
                """INSERT INTO pilot_release_decision
                   (decision_id, workspace_key, revision, state, checklist_fingerprint, checklist, scope,
                    evidence_references, risks, rollback_criteria, actor_ref, actor_role, reason, environment,
                    external_write_stop, recovery_evidence, correlation_id, request_id, created_at)
                   VALUES (?, ?, 1, 'prepared', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, ?)""",
                (decision_id, self.workspace_key, normalized_checklist["fingerprint"], _canonical(normalized_checklist),
                 _canonical(normalized_scope), _canonical(evidence), _canonical(normalized_risks), _canonical(criteria),
                 current.identity_ref, current.role, "prepare", normalized_scope["environment"], correlation_id, request_id, created_at),
            )
            for item in exception_values:
                exception_id = item["exception_id"] or "pex_" + hashlib.sha256(
                    _canonical({key: value for key, value in item.items() if key != "exception_id"}).encode()
                ).hexdigest()[:32]
                db.execute(
                    """INSERT INTO pilot_release_exception
                       (exception_id, decision_id, workspace_key, blocker_code, owner_ref, owner_role, rationale,
                        compensating_control, risk_treatment, expires_at, rollback_criteria, correlation_id, request_id, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (exception_id, decision_id, self.workspace_key, item["blocker_code"], item["owner_ref"],
                     item["owner_role"], item["rationale"], item["compensating_control"], item["risk_treatment"],
                     item["expires_at"], item["rollback_criteria"], item["correlation_id"], request_id, created_at),
                )
            row = self._decision_row(db, decision_id)
            return self._row_result(db, row)

    def record_exception(self, decision_id, exception, context=None, request_id=None):
        current = self._write_context(context)
        request_id = request_id if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id) else token_hex(16)
        with closing(self.store.connect()) as db, db:
            row = self._decision_row(db, decision_id)
            if not row:
                raise PilotReleaseError("The release decision is unavailable.", "decision_unavailable")
            self._visible(current, row)
            if row["state"] not in {"prepared", "approved"}:
                raise PilotReleaseError("Exceptions cannot be added to this decision state.", "invalid_transition")
            item = validate_exception(exception, self.workspace_key, current.identity_ref, current.role)
            exception_id = item["exception_id"] or "pex_" + hashlib.sha256(
                _canonical({key: value for key, value in item.items() if key != "exception_id"}).encode()
            ).hexdigest()[:32]
            existing = db.execute(
                "SELECT * FROM pilot_release_exception WHERE workspace_key=? AND decision_id=? AND blocker_code=?",
                (self.workspace_key, decision_id, item["blocker_code"]),
            ).fetchone()
            if existing:
                if existing["exception_id"] != exception_id or existing["expires_at"] != item["expires_at"]:
                    raise PilotReleaseError("The exception history is immutable.", "exception_conflict")
                return self._row_result(db, row, reused=True)
            collision = db.execute(
                "SELECT decision_id FROM pilot_release_exception WHERE workspace_key=? AND exception_id=?",
                (self.workspace_key, exception_id),
            ).fetchone()
            if collision:
                raise PilotReleaseError("The release exception identifier is already in use.", "exception_conflict")
            db.execute(
                """INSERT INTO pilot_release_exception
                   (exception_id, decision_id, workspace_key, blocker_code, owner_ref, owner_role, rationale,
                    compensating_control, risk_treatment, expires_at, rollback_criteria, correlation_id, request_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (exception_id, decision_id, self.workspace_key, item["blocker_code"], item["owner_ref"], item["owner_role"],
                 item["rationale"], item["compensating_control"], item["risk_treatment"], item["expires_at"],
                 item["rollback_criteria"], item["correlation_id"], request_id, _created_at()),
            )
            return self._row_result(db, self._decision_row(db, decision_id))

    def attest(self, decision_id, role, rationale, context=None, request_id=None, correlation_id=None):
        current = self._write_context(context)
        if role not in ATTESTATION_ROLES or current.role != role:
            raise PilotReleaseError("The authenticated role cannot provide this attestation.", "attestation_role_denied")
        rationale = _safe_text(rationale, "attestation rationale")
        request_id = request_id if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id) else token_hex(16)
        correlation_id = _safe_code(correlation_id or request_id, "correlation ID")
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._decision_row(db, decision_id)
            if not row:
                raise PilotReleaseError("The release decision is unavailable.", "decision_unavailable")
            self._visible(current, row)
            existing = db.execute(
                "SELECT * FROM pilot_release_attestation WHERE workspace_key=? AND decision_id=? AND role=?",
                (self.workspace_key, decision_id, role),
            ).fetchone()
            fingerprint = hashlib.sha256(_canonical({
                "decision_id": decision_id, "role": role, "actor_ref": current.identity_ref,
                "rationale": rationale, "checklist_fingerprint": row["checklist_fingerprint"],
            }).encode()).hexdigest()
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise PilotReleaseError("The attestation history is immutable.", "attestation_conflict")
                return self._row_result(db, row, reused=True)
            if row["state"] != "prepared":
                raise PilotReleaseError("Attestations must be recorded before approval.", "invalid_transition")
            previous = ATTESTATION_ROLES[:ATTESTATION_ROLES.index(role)]
            present = {item["role"] for item in db.execute(
                "SELECT role FROM pilot_release_attestation WHERE workspace_key=? AND decision_id=?",
                (self.workspace_key, decision_id),
            )}
            if any(item not in present for item in previous):
                raise PilotReleaseError("Attestations must be recorded in Compliance, Product, Operations order.", "attestation_order")
            attestation_id = "patt_" + fingerprint[:32]
            created_at = _created_at()
            db.execute(
                """INSERT INTO pilot_release_attestation
                   (attestation_id, decision_id, workspace_key, role, actor_ref, rationale, fingerprint,
                    correlation_id, request_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (attestation_id, decision_id, self.workspace_key, role, current.identity_ref, rationale,
                 fingerprint, correlation_id, request_id, created_at),
            )
            return self._row_result(db, self._decision_row(db, decision_id))

    def _approval_blockers(self, db, row):
        checklist = json.loads(row["checklist"])
        blockers = list(checklist.get("blockers", []))
        exceptions = db.execute(
            "SELECT blocker_code, owner_ref, expires_at, rationale, compensating_control, risk_treatment "
            "FROM pilot_release_exception WHERE workspace_key=? AND decision_id=?",
            (self.workspace_key, row["decision_id"]),
        ).fetchall()
        active = {}
        now = self.clock()
        for item in exceptions:
            try:
                expires = datetime.fromisoformat(item["expires_at"].replace("Z", "+00:00"))
            except (TypeError, ValueError):
                blockers.append("exception_malformed")
                continue
            if not item["owner_ref"] or expires <= now or not item["rationale"] or not item["compensating_control"] or not item["risk_treatment"]:
                blockers.append("exception_invalid_or_expired")
            else:
                active[item["blocker_code"]] = item
        for code in list(dict.fromkeys(checklist.get("blockers", []))):
            if code in active:
                blockers.remove(code) if code in blockers else None
            elif code not in blockers:
                blockers.append(f"exception_missing_{code}")
        return list(dict.fromkeys(blockers))

    def approve(self, decision_id, checklist=None, context=None, expected_revision=None,
                request_id=None, correlation_id=None):
        current = self._write_context(context, {"operations"})
        request_id = request_id if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id) else token_hex(16)
        correlation_id = _safe_code(correlation_id or request_id, "correlation ID")
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._decision_row(db, decision_id)
            if not row:
                raise PilotReleaseError("The release decision is unavailable.", "decision_unavailable")
            self._visible(current, row)
            if row["state"] == "approved":
                if checklist is not None:
                    checked = validate_checklist(checklist, self.workspace_key)
                    if checked["fingerprint"] != row["checklist_fingerprint"]:
                        raise PilotReleaseError("Checklist evidence changed after approval.", "evidence_conflict")
                return self._row_result(db, row, reused=True)
            if expected_revision is not None and row["revision"] != expected_revision:
                raise PilotReleaseError("The release revision is stale.", "stale_revision")
            if row["state"] != "prepared":
                raise PilotReleaseError("The release transition is invalid.", "invalid_transition")
            if checklist is not None:
                checked = validate_checklist(checklist, self.workspace_key)
                if checked["fingerprint"] != row["checklist_fingerprint"]:
                    raise PilotReleaseError("Checklist evidence changed after preparation.", "evidence_conflict")
            blockers = self._approval_blockers(db, row)
            if blockers:
                raise PilotReleaseError("Mandatory release evidence is blocked or incomplete.", "approval_blocked")
            present = {item["role"] for item in db.execute(
                "SELECT role FROM pilot_release_attestation WHERE workspace_key=? AND decision_id=?",
                (self.workspace_key, decision_id),
            )}
            if set(ATTESTATION_ROLES) - present:
                raise PilotReleaseError("Compliance, Product, and Operations attestations are required.", "attestation_missing")
            db.execute(
                """INSERT INTO pilot_release_decision
                   (decision_id, workspace_key, revision, state, checklist_fingerprint, checklist, scope,
                    evidence_references, risks, rollback_criteria, actor_ref, actor_role, reason, environment,
                    external_write_stop, recovery_evidence, correlation_id, request_id, created_at)
                   SELECT decision_id, workspace_key, revision + 1, 'approved', checklist_fingerprint, checklist, scope,
                    evidence_references, risks, rollback_criteria, ?, 'operations', 'approve', environment,
                    0, NULL, ?, ?, ? FROM pilot_release_decision
                    WHERE workspace_key=? AND decision_id=? AND revision=?""",
                (current.identity_ref, correlation_id, request_id, _created_at(),
                 self.workspace_key, decision_id, row["revision"]),
            )
            return self._row_result(db, self._decision_row(db, decision_id))

    def transition(self, decision_id, action, reason, context=None, expected_revision=None,
                   environment=None, external_write_stop=False, recovery_evidence=None,
                   request_id=None, correlation_id=None):
        roles = {"operations"} if action in {"rollback", "withdraw"} else WRITE_ROLES
        current = self._write_context(context, roles)
        if action not in {"reject", "rollback", "withdraw"}:
            raise PilotReleaseError("The release action is invalid.", "invalid_transition")
        reason = _safe_text(reason, "reason")
        environment = _safe_code(environment or "staging", "environment")
        if not isinstance(external_write_stop, bool):
            raise PilotReleaseError("The external-write stop flag is invalid.", "release_invalid")
        if action in {"rollback", "withdraw"}:
            if not external_write_stop:
                raise PilotReleaseError("Rollback or withdrawal requires the external-write stop record.", "external_write_stop_missing")
            if not isinstance(recovery_evidence, (dict, list)) or not recovery_evidence or _contains_forbidden(recovery_evidence):
                raise PilotReleaseError("Rollback or withdrawal evidence is required.", "recovery_evidence_missing")
            _bounded_json(recovery_evidence, "recovery evidence", 20000)
        request_id = request_id if isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id) else token_hex(16)
        correlation_id = _safe_code(correlation_id or request_id, "correlation ID")
        target = {"reject": "rejected", "rollback": "rolled_back", "withdraw": "withdrawn"}[action]
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._decision_row(db, decision_id)
            if not row:
                raise PilotReleaseError("The release decision is unavailable.", "decision_unavailable")
            self._visible(current, row)
            prior_request = db.execute(
                "SELECT * FROM pilot_release_decision WHERE workspace_key=? AND decision_id=? AND request_id=?",
                (self.workspace_key, decision_id, request_id),
            ).fetchone()
            if prior_request:
                if prior_request["state"] == target:
                    return self._row_result(db, prior_request, reused=True)
                raise PilotReleaseError("The request is bound to a different release transition.", "request_conflict")
            if expected_revision is not None and row["revision"] != expected_revision:
                raise PilotReleaseError("The release revision is stale.", "stale_revision")
            if action == "reject" and row["state"] != "prepared":
                raise PilotReleaseError("Only a prepared release can be rejected.", "invalid_transition")
            if action in {"rollback", "withdraw"} and row["state"] != "approved":
                raise PilotReleaseError("Only an approved release can be rolled back or withdrawn.", "invalid_transition")
            stored_scope = json.loads(row["scope"])
            if stored_scope.get("environment") != environment:
                raise PilotReleaseError("The release environment cannot change mid-decision.", "scope_conflict")
            db.execute(
                """INSERT INTO pilot_release_decision
                   (decision_id, workspace_key, revision, state, checklist_fingerprint, checklist, scope,
                    evidence_references, risks, rollback_criteria, actor_ref, actor_role, reason, environment,
                    external_write_stop, recovery_evidence, correlation_id, request_id, created_at)
                   SELECT decision_id, workspace_key, revision + 1, ?, checklist_fingerprint, checklist, scope,
                    evidence_references, risks, rollback_criteria, ?, ?, ?, ?, ?, ?, ?, ?, ?
                   FROM pilot_release_decision WHERE workspace_key=? AND decision_id=? AND revision=?""",
                (target, current.identity_ref, current.role, reason, environment, int(external_write_stop),
                 _canonical(recovery_evidence) if recovery_evidence is not None else None,
                 correlation_id, request_id, _created_at(), self.workspace_key, decision_id, row["revision"]),
            )
            return self._row_result(db, self._decision_row(db, decision_id))

    def reject(self, decision_id, reason, **kwargs):
        return self.transition(decision_id, "reject", reason, **kwargs)

    def rollback(self, decision_id, reason, **kwargs):
        return self.transition(decision_id, "rollback", reason, **kwargs)

    def withdraw(self, decision_id, reason, **kwargs):
        return self.transition(decision_id, "withdraw", reason, **kwargs)

    def get(self, decision_id, context=None):
        return self._result_by_id(decision_id, context)

    def decisions(self, context=None):
        current = self._read_context(context)
        with closing(self.store.connect()) as db:
            rows = db.execute(
                "SELECT d.* FROM pilot_release_decision d JOIN (SELECT decision_id, MAX(revision) revision "
                "FROM pilot_release_decision WHERE workspace_key=? GROUP BY decision_id) latest "
                "ON latest.decision_id=d.decision_id AND latest.revision=d.revision "
                "WHERE d.workspace_key=? ORDER BY d.created_at DESC, d.id DESC",
                (self.workspace_key, self.workspace_key),
            ).fetchall()
            visible = []
            for row in rows:
                try:
                    self._visible(current, row)
                except PilotReleaseError:
                    continue
                visible.append(self._row_result(db, row))
            return visible

    def latest(self, context=None):
        items = self.decisions(context=context)
        return items[0] if items else None

    def checklist(self, context=None, decision_id=None):
        """Return the latest or selected decision as a safe release projection."""
        return self.get(decision_id, context=context) if decision_id else self.latest(context=context)


def validate_record(row, workspace_key):
    """Validate one imported decision/attestation/exception record envelope."""
    if not isinstance(row, dict) or row.get("workspace_key") != workspace_key:
        raise PilotReleaseError("The transfer release workspace is invalid.", "transfer_invalid")
    if row.get("decision_id") and not re.fullmatch(r"prel_[a-f0-9]{32}\Z", row["decision_id"]):
        raise PilotReleaseError("The transfer decision identifier is invalid.", "transfer_invalid")
    if row.get("attestation_id") and not re.fullmatch(r"patt_[a-f0-9]{32}\Z", row["attestation_id"]):
        raise PilotReleaseError("The transfer attestation identifier is invalid.", "transfer_invalid")
    if row.get("exception_id") and not re.fullmatch(r"pex_[a-f0-9]{32}\Z", row["exception_id"]):
        raise PilotReleaseError("The transfer exception identifier is invalid.", "transfer_invalid")
    return True
