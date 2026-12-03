"""Reusable, fail-closed authorization boundaries for application services."""

from contextlib import closing
from dataclasses import dataclass
import json
import re


_WORKSPACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_ROLES = frozenset({"analyst", "compliance", "product", "operations", "audit"})


class AuthorizationDenied(PermissionError):
    """A generic denial that never carries protected resource details."""

    code = "access_denied"
    status = "404 Not Found"

    def __init__(self, code="access_denied"):
        self.code = code if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", code) else self.code
        super().__init__("The requested resource is unavailable.")


@dataclass(frozen=True)
class AuthorizationContext:
    """The verified identity and selected scope for one protected operation."""

    identity_ref: str
    issuer: str | None
    workspace_key: str
    role: str
    entities: frozenset[str] | None = None
    membership_version: int | None = None
    entity: str | None = None
    revision: int | None = None
    request_id: str | None = None

    def permits(self, entity=None):
        target = entity if entity is not None else self.entity
        return target is None or self.entities is None or target in self.entities

    def envelope(self, operation, entity=None, revision=None, request_id=None):
        return BackgroundAuthorizationEnvelope(
            identity_ref=self.identity_ref,
            issuer=self.issuer,
            workspace_key=self.workspace_key,
            role=self.role,
            entity=entity if entity is not None else self.entity,
            revision=revision if revision is not None else self.revision,
            membership_version=self.membership_version,
            operation=operation,
            request_id=request_id or self.request_id,
        )


@dataclass(frozen=True)
class BackgroundAuthorizationEnvelope:
    """Portable authorization facts for future work; it is never a grant."""

    identity_ref: str
    issuer: str | None
    workspace_key: str
    role: str
    operation: str
    entity: str | None = None
    revision: int | None = None
    membership_version: int | None = None
    request_id: str | None = None

    def __post_init__(self):
        if not isinstance(self.identity_ref, str) or not self.identity_ref or len(self.identity_ref) > 256:
            raise AuthorizationDenied("invalid_envelope")
        if self.issuer is not None and (not isinstance(self.issuer, str) or not self.issuer or len(self.issuer) > 512):
            raise AuthorizationDenied("invalid_envelope")
        if not _WORKSPACE.fullmatch(self.workspace_key or ""):
            raise AuthorizationDenied("invalid_scope")
        if self.role not in _ROLES:
            raise AuthorizationDenied("invalid_role")
        if not isinstance(self.operation, str) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", self.operation):
            raise AuthorizationDenied("invalid_operation")
        if self.entity is not None and (not isinstance(self.entity, str) or not self.entity or len(self.entity) > 300
                                        or any(ord(char) < 32 for char in self.entity)):
            raise AuthorizationDenied("invalid_entity")
        if self.revision is not None and (not isinstance(self.revision, int) or isinstance(self.revision, bool) or self.revision < 1):
            raise AuthorizationDenied("invalid_revision")
        if self.membership_version is not None and (not isinstance(self.membership_version, int)
                                                     or isinstance(self.membership_version, bool)
                                                     or self.membership_version < 1):
            raise AuthorizationDenied("invalid_membership")
        if self.request_id is not None and (not isinstance(self.request_id, str) or not self.request_id or len(self.request_id) > 128):
            raise AuthorizationDenied("invalid_request")

    def as_dict(self):
        return {
            "identity_ref": self.identity_ref,
            "issuer": self.issuer,
            "workspace_key": self.workspace_key,
            "role": self.role,
            "operation": self.operation,
            "entity": self.entity,
            "revision": self.revision,
            "membership_version": self.membership_version,
            "request_id": self.request_id,
        }

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise AuthorizationDenied("invalid_envelope")
        allowed = {"identity_ref", "issuer", "workspace_key", "role", "operation", "entity", "revision", "membership_version", "request_id"}
        if set(value) != allowed:
            raise AuthorizationDenied("invalid_envelope")
        return cls(**value)

    def reauthorize(self, store, entity=None, revision=None, roles=None):
        if entity is not None and entity != self.entity:
            raise AuthorizationDenied("scope_denied")
        if self.revision is not None and revision is not None and self.revision != revision:
            raise AuthorizationDenied("revision_denied")
        if roles is not None and self.role not in set(roles):
            raise AuthorizationDenied("role_denied")
        context = resolve_context(
            store, self.identity_ref, self.issuer, self.workspace_key,
            entity=self.entity,
            revision=self.revision,
            roles={self.role},
        )
        if self.membership_version is not None and context.membership_version != self.membership_version:
            # A changed membership is deliberately re-evaluated, never silently broadened.
            if not context.permits(entity if entity is not None else self.entity):
                raise AuthorizationDenied("stale_access")
        return context


def _latest_memberships(db, identity_ref, issuer):
    return db.execute(
        """SELECT m.* FROM workspace_membership AS m
           JOIN (SELECT workspace_key, MAX(version) AS version
                 FROM workspace_membership
                 WHERE identity_ref = ? AND (CAST(? AS TEXT) IS NULL OR issuer = ?)
                 GROUP BY workspace_key) AS latest
             ON latest.workspace_key = m.workspace_key AND latest.version = m.version
          WHERE m.identity_ref = ? AND (CAST(? AS TEXT) IS NULL OR m.issuer = ?)""",
        (identity_ref, issuer, issuer, identity_ref, issuer, issuer),
    ).fetchall()


def resolve_context(store, identity_ref, issuer=None, workspace_key=None, entity=None, revision=None, roles=None,
                    request_id=None):
    """Select and revalidate one current membership from a shared database."""
    if not isinstance(identity_ref, str) or not identity_ref or not isinstance(issuer, (str, type(None))):
        raise AuthorizationDenied("identity_unavailable")
    if workspace_key is not None and not _WORKSPACE.fullmatch(workspace_key):
        raise AuthorizationDenied("invalid_scope")
    with closing(store.connect()) as db:
        rows = _latest_memberships(db, identity_ref, issuer)
    active = [row for row in rows if bool(row["active"])]
    if workspace_key is None:
        if len(active) != 1:
            raise AuthorizationDenied("workspace_selection_required" if len(active) > 1 else "membership_unavailable")
        row = active[0]
    else:
        row = next((candidate for candidate in active if candidate["workspace_key"] == workspace_key), None)
        if row is None:
            raise AuthorizationDenied("membership_unavailable")
    try:
        decoded_entities = None if row["grants"] is None else json.loads(row["grants"])
        if decoded_entities is not None and (not isinstance(decoded_entities, list)
                                              or any(not isinstance(item, str) for item in decoded_entities)):
            raise ValueError
        entities = None if decoded_entities is None else frozenset(decoded_entities)
    except (TypeError, ValueError, UnicodeError):
        raise AuthorizationDenied("membership_unavailable") from None
    context = AuthorizationContext(
        identity_ref=identity_ref,
        issuer=row["issuer"],
        workspace_key=row["workspace_key"],
        role=row["role"],
        entities=entities,
        membership_version=int(row["version"]),
        entity=entity,
        revision=revision,
        request_id=request_id,
    )
    if entity is not None and not context.permits(entity):
        raise AuthorizationDenied("scope_denied")
    if revision is not None and (not isinstance(revision, int) or isinstance(revision, bool) or revision < 1):
        raise AuthorizationDenied("revision_denied")
    if roles and context.role not in set(roles):
        raise AuthorizationDenied("role_denied")
    return context


def active_workspace_choices(store, identity_ref, issuer=None):
    """Return the current identity's selectable active workspaces."""
    with closing(store.connect()) as db:
        rows = _latest_memberships(db, identity_ref, issuer)
    return tuple({"workspace_key": row["workspace_key"], "role": row["role"]}
                 for row in rows if bool(row["active"]))


def local_context(store, account, request_id=None, workspace_key=None, entity=None, revision=None):
    """Create a context for the deliberately supported local development auth mode."""
    workspace_key = workspace_key or store.workspace_key
    if workspace_key != store.workspace_key:
        raise AuthorizationDenied("scope_denied")
    return AuthorizationContext(
        identity_ref=f"local:{account.name}", issuer="local", workspace_key=workspace_key,
        role=account.role, entities=account.entities, entity=entity, revision=revision,
        request_id=request_id,
    )


def require_context(context, store, entity=None, revision=None, roles=None):
    """Recheck current membership and requested scope at every service boundary."""
    if context is None:
        # Preserve the legacy local API only for a membership-free workspace.
        # Once hosted memberships exist, callers must carry an explicit
        # request context through the boundary.
        with closing(store.connect()) as db:
            if db.execute("SELECT 1 FROM workspace_membership WHERE workspace_key = ? AND active = 1 LIMIT 1",
                          (store.workspace_key,)).fetchone():
                raise AuthorizationDenied("context_required")
        role = next(iter(roles)) if roles and len(roles) == 1 else "analyst"
        context = AuthorizationContext("local:service", "local", store.workspace_key, role,
                                       entity=entity, revision=revision)
    if not isinstance(context, AuthorizationContext):
        raise AuthorizationDenied("context_required")
    if context.workspace_key != store.workspace_key:
        raise AuthorizationDenied("scope_denied")
    if context.revision is not None and revision is not None and context.revision != revision:
        raise AuthorizationDenied("revision_denied")
    if context.identity_ref.startswith("local:"):
        current = context
    else:
        current = resolve_context(store, context.identity_ref, context.issuer, context.workspace_key,
                                 entity=entity if entity is not None else context.entity,
                                 revision=revision if revision is not None else context.revision,
                                 roles=roles, request_id=context.request_id)
    target = entity if entity is not None else current.entity
    if target is not None and not current.permits(target):
        raise AuthorizationDenied("scope_denied")
    requested_revision = revision if revision is not None else current.revision
    if current.revision is not None and requested_revision is not None and current.revision != requested_revision:
        raise AuthorizationDenied("revision_denied")
    return current


def denial_evidence(error, request_id=None):
    """Return correlation-only denial telemetry with no identifiers or content."""
    return {"outcome": "denied", "code": getattr(error, "code", "access_denied"), "request_id": request_id}
