"""Workspace-owned membership versions, grants, and audit history."""

from contextlib import closing
from dataclasses import dataclass
import json
import re

from .identity import stable_identity_reference


SUPPORTED_ROLES = frozenset({"analyst", "compliance", "product", "operations", "audit"})
IDENTITY_REFERENCE = re.compile(r"oidc:[0-9a-f]{32}\Z")
MAX_REASON_LENGTH = 2000


class MembershipError(ValueError):
    """A safe membership validation or authorization failure."""

    code = "membership_unavailable"


@dataclass(frozen=True)
class Membership:
    id: int
    workspace_key: str
    identity_ref: str
    issuer: str
    role: str
    entities: frozenset[str] | None
    active: bool
    version: int
    previous_id: int | None
    created_at: str
    updated_at: str
    actor_ref: str
    reason: str

    @property
    def is_workspace_admin(self):
        return self.active and self.entities is None and self.role in {"compliance", "product"}

    def permits(self, entity):
        return self.entities is None or entity in self.entities

    def as_account(self):
        from .access import Account
        return Account(self.identity_ref, self.role, "", self.entities, self.identity_ref)


def _safe_text(value, name, maximum):
    if not isinstance(value, str) or not value or len(value) > maximum or any(ord(char) < 32 for char in value):
        raise MembershipError
    return value


def _decode_entities(value):
    if value is None:
        return None
    try:
        decoded = json.loads(value)
    except (TypeError, ValueError, UnicodeError):
        raise MembershipError from None
    if not isinstance(decoded, list) or not all(isinstance(item, str) for item in decoded):
        raise MembershipError
    return frozenset(decoded)


def _row_membership(row):
    return Membership(
        int(row["id"]), row["workspace_key"], row["identity_ref"], row["issuer"], row["role"],
        _decode_entities(row["grants"]), bool(row["active"]), int(row["version"]),
        int(row["previous_id"]) if row["previous_id"] is not None else None,
        row["created_at"], row["updated_at"], row["actor_ref"], row["reason"],
    )


class MembershipStore:
    """Transactional membership owner for one deployment workspace."""

    def __init__(self, store):
        self.store = store
        self.workspace_key = store.workspace_key

    def _latest_row(self, db, identity_ref, issuer=None):
        params = [self.workspace_key, identity_ref]
        issuer_clause = ""
        if issuer is not None:
            issuer_clause = " AND issuer = ?"
            params.append(issuer)
        return db.execute(
            "SELECT * FROM workspace_membership WHERE workspace_key = ? AND identity_ref = ?"
            + issuer_clause + " ORDER BY version DESC, id DESC LIMIT 1", tuple(params),
        ).fetchone()

    def _row_by_id(self, db, membership_id):
        return db.execute(
            "SELECT * FROM workspace_membership WHERE workspace_key = ? AND id = ?",
            (self.workspace_key, membership_id),
        ).fetchone()

    def _known_entities(self, db):
        names = set()
        for row in db.execute(
                "SELECT payload FROM catalog_revision WHERE kind = 'profile' AND "
                "(workspace_key = ? OR (workspace_key IS NULL AND ? = (SELECT key FROM workspace_identity WHERE singleton = 1)))",
                (self.workspace_key, self.workspace_key)).fetchall():
            try:
                payload = json.loads(row["payload"])
            except (TypeError, ValueError, UnicodeError):
                continue
            if isinstance(payload, dict) and isinstance(payload.get("entity"), str):
                names.add(payload["entity"])
        for row in db.execute(
                "SELECT payload FROM assessment_revision WHERE "
                "(workspace_key = ? OR (workspace_key IS NULL AND ? = (SELECT key FROM workspace_identity WHERE singleton = 1)))",
                (self.workspace_key, self.workspace_key)).fetchall():
            try:
                payload = json.loads(row["payload"])
            except (TypeError, ValueError, UnicodeError):
                continue
            if isinstance(payload, dict) and isinstance(payload.get("entity"), str):
                names.add(payload["entity"])
        return names

    def normalize_identity(self, identity, issuer):
        issuer = _safe_text(issuer, "issuer", 512)
        identity = _safe_text(identity, "identity", 256)
        if IDENTITY_REFERENCE.fullmatch(identity):
            return identity, issuer
        return stable_identity_reference(issuer, identity), issuer

    def validate_grants(self, entities, db=None, allow_unknown=False):
        if entities is None or entities == "":
            return None
        if isinstance(entities, str):
            values = [item.strip() for item in entities.split(",") if item.strip()]
        elif isinstance(entities, (list, tuple, set, frozenset)):
            values = list(entities)
        else:
            raise MembershipError
        if (not values or any(not isinstance(item, str) or not item or item.strip() != item or len(item) > 300
                              or any(ord(char) < 32 for char in item) for item in values)):
            raise MembershipError
        if len(set(values)) != len(values):
            raise MembershipError
        if db is not None and not allow_unknown and not set(values) <= self._known_entities(db):
            raise MembershipError
        return frozenset(values)

    def _validate_change(self, db, identity, issuer, role, entities, reason, allow_unknown=False):
        identity_ref, issuer = self.normalize_identity(identity, issuer)
        if role not in SUPPORTED_ROLES:
            raise MembershipError
        reason = _safe_text(reason, "reason", MAX_REASON_LENGTH)
        entities = self.validate_grants(entities, db, allow_unknown=allow_unknown)
        return identity_ref, issuer, role, entities, reason

    def _insert_version(self, db, current, identity_ref, issuer, role, entities, active, actor_ref, reason, action, request_id):
        actor_ref = _safe_text(actor_ref, "actor", 256)
        request_id = _safe_text(request_id or "unknown", "request", 64)
        version = (current.version + 1) if current else 1
        previous_id = current.id if current else None
        grants = None if entities is None else json.dumps(sorted(entities), ensure_ascii=False, separators=(",", ":"))
        columns = "workspace_key, identity_ref, issuer, role, grants, active, version, previous_id, actor_ref, reason"
        values = (self.workspace_key, identity_ref, issuer, role, grants, int(active), version, previous_id, actor_ref, reason)
        statement = f"INSERT INTO workspace_membership ({columns}) VALUES ({', '.join('?' for _ in values)})"
        if getattr(self.store, "dialect", "sqlite") == "postgres":
            statement += " RETURNING id"
        cursor = db.execute(statement, values)
        membership_id = cursor.fetchone()[0] if getattr(self.store, "dialect", "sqlite") == "postgres" else cursor.lastrowid
        if membership_id is None:
            membership_id = db.execute(
                "SELECT id FROM workspace_membership WHERE workspace_key = ? AND identity_ref = ? AND version = ?",
                (self.workspace_key, identity_ref, version),
            ).fetchone()[0]
        audit = (
            self.workspace_key, membership_id, identity_ref, issuer, action, actor_ref,
            reason, request_id or "unknown",
        )
        db.execute(
            "INSERT INTO membership_audit (workspace_key, membership_id, identity_ref, issuer, action, actor_ref, reason, request_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", audit,
        )
        return _row_membership(db.execute("SELECT * FROM workspace_membership WHERE id = ?", (membership_id,)).fetchone())

    def resolve(self, identity_ref, issuer):
        if not IDENTITY_REFERENCE.fullmatch(identity_ref or ""):
            return None
        with closing(self.store.connect()) as db:
            row = self._latest_row(db, identity_ref, issuer)
            if not row or not row["active"]:
                return None
            return _row_membership(row)

    def has_history(self, identity_ref):
        with closing(self.store.connect()) as db:
            return bool(db.execute(
                "SELECT 1 FROM workspace_membership WHERE workspace_key = ? AND identity_ref = ? LIMIT 1",
                (self.workspace_key, identity_ref),
            ).fetchone())

    def bootstrap_legacy(self, identity, account, request_id=None):
        """Materialize an existing Story 3.1 named-account mapping once."""
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._latest_row(db, identity.identity_reference, identity.issuer)
            if current:
                return _row_membership(current) if current["active"] else None
            values = self._validate_change(
                db, identity.identity_reference, identity.issuer, account.role,
                account.entities, "Imported from the approved local account mapping.", allow_unknown=True,
            )
            return self._insert_version(
                db, None, *values[:2], values[2], values[3], True, "system:story-3-1", values[4],
                "legacy_bootstrap", request_id,
            )

    def list_current(self):
        with closing(self.store.connect()) as db:
            rows = db.execute(
                "SELECT m.* FROM workspace_membership AS m "
                "JOIN (SELECT identity_ref, MAX(version) AS version FROM workspace_membership "
                "WHERE workspace_key = ? GROUP BY identity_ref) AS latest "
                "ON latest.identity_ref = m.identity_ref AND latest.version = m.version "
                "WHERE m.workspace_key = ? ORDER BY m.identity_ref",
                (self.workspace_key, self.workspace_key),
            ).fetchall()
            return [_row_membership(row) for row in rows]

    def history(self, identity_ref=None):
        with closing(self.store.connect()) as db:
            if identity_ref:
                rows = db.execute(
                    "SELECT * FROM workspace_membership WHERE workspace_key = ? AND identity_ref = ? ORDER BY version DESC",
                    (self.workspace_key, identity_ref),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM workspace_membership WHERE workspace_key = ? ORDER BY identity_ref, version DESC",
                    (self.workspace_key,),
                ).fetchall()
            return [_row_membership(row) for row in rows]

    def audit_events(self, identity_ref=None, limit=200):
        try:
            limit = max(1, min(int(limit), 1000))
        except (TypeError, ValueError):
            raise MembershipError
        with closing(self.store.connect()) as db:
            if identity_ref:
                rows = db.execute(
                    "SELECT * FROM membership_audit WHERE workspace_key = ? AND identity_ref = ? ORDER BY id DESC LIMIT ?",
                    (self.workspace_key, identity_ref, limit),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM membership_audit WHERE workspace_key = ? ORDER BY id DESC LIMIT ?",
                    (self.workspace_key, limit),
                ).fetchall()
            return rows

    def add(self, identity, issuer, role, entities, actor_ref, reason, request_id=None):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            values = self._validate_change(db, identity, issuer, role, entities, reason)
            current = self._latest_row(db, values[0], values[1])
            if current:
                raise MembershipError
            return self._insert_version(db, None, *values[:2], values[2], values[3], True, actor_ref, values[4], "added", request_id)

    def update(self, membership_id, role, entities, actor_ref, reason, request_id=None):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row_by_id(db, membership_id)
            if not row:
                raise MembershipError
            current = self._latest_row(db, row["identity_ref"], row["issuer"])
            if not current or int(current["id"]) != int(membership_id) or not current["active"]:
                raise MembershipError
            values = self._validate_change(db, current["identity_ref"], current["issuer"], role, entities, reason)
            old_entities = _decode_entities(current["grants"])
            if current["role"] == role and old_entities == values[3]:
                return _row_membership(current)
            return self._insert_version(db, _row_membership(current), *values[:2], values[2], values[3], True, actor_ref, values[4], "updated", request_id)

    def deactivate(self, membership_id, actor_ref, reason, request_id=None):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row_by_id(db, membership_id)
            if not row:
                raise MembershipError
            current = self._latest_row(db, row["identity_ref"], row["issuer"])
            if not current or int(current["id"]) != int(membership_id):
                raise MembershipError
            if not current["active"]:
                return _row_membership(current)
            reason = _safe_text(reason, "reason", MAX_REASON_LENGTH)
            return self._insert_version(
                db, _row_membership(current), current["identity_ref"], current["issuer"], current["role"],
                _decode_entities(current["grants"]), False, actor_ref, reason, "deactivated", request_id,
            )

    def reactivate(self, membership_id, actor_ref, reason, request_id=None):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row_by_id(db, membership_id)
            if not row:
                raise MembershipError
            current = self._latest_row(db, row["identity_ref"], row["issuer"])
            if not current or int(current["id"]) != int(membership_id):
                raise MembershipError
            if current["active"]:
                return _row_membership(current)
            values = self._validate_change(
                db, current["identity_ref"], current["issuer"], current["role"],
                _decode_entities(current["grants"]), reason,
            )
            return self._insert_version(db, _row_membership(current), *values[:2], values[2], values[3], True, actor_ref, values[4], "reactivated", request_id)
