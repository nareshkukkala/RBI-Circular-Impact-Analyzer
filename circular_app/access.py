"""Named local workspace accounts and entity grants."""
from dataclasses import dataclass
from base64 import b64encode
from hmac import compare_digest
import json
import re

from .identity import IdentityError


@dataclass(frozen=True)
class Account:
    name: str
    role: str
    password: str
    entities: frozenset[str] | None = None
    identity: str | None = None

    def permits(self, entity):
        return self.entities is None or entity in self.entities


def configured_accounts(path):
    with path.open(encoding="utf-8") as stream:
        contents = json.load(stream)
    if not isinstance(contents, list) or not contents:
        raise ValueError("Provide a nonempty JSON array of accounts.")
    accounts = []
    used = set()
    used_identities = set()
    for entry in contents:
        if not isinstance(entry, dict):
            raise ValueError("Each account must be a JSON object.")
        name, role, password = (entry.get(key) for key in ("name", "role", "password"))
        entities = entry.get("entities")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", name)
                or name in used or role not in {"analyst", "compliance", "product", "operations", "audit"}
                or not isinstance(password, str) or len(password) < 12):
            raise ValueError("Provide unique account names, a valid role, and passwords of at least 12 characters.")
        identity = entry.get("identity")
        if identity is not None and (not isinstance(identity, str) or not identity.strip() or len(identity) > 256):
            raise ValueError("Hosted identity mappings must be nonempty strings no longer than 256 characters.")
        if identity is not None and identity in used_identities:
            raise ValueError("Hosted identity mappings must be unique.")
        if entities is not None and (not isinstance(entities, list) or
                                     not all(isinstance(value, str) and value.strip() for value in entities)):
            raise ValueError("Entity grants must be an array of exact entity names or null for workspace-wide access.")
        accounts.append(Account(name, role, password, frozenset(entities) if entities is not None else None, identity))
        used.add(name)
        if identity is not None:
            used_identities.add(identity)
    return accounts


def authenticate(accounts, authorization):
    supplied = authorization.encode("utf-8")
    for account in accounts:
        expected = b"Basic " + b64encode(f"{account.name}:{account.password}".encode())
        if compare_digest(supplied, expected):
            return account
    return None


def authenticate_hosted(accounts, verifier, authorization):
    """Verify a hosted token, then resolve it to a configured named account."""
    identity = verifier.verify(authorization)
    account = account_for_identity(accounts, identity)
    if account is None:
        raise IdentityError
    return account, identity


def account_for_identity(accounts, identity):
    """Resolve a verified identity through the legacy development mapping."""
    subject_matches = [account for account in accounts if account.identity == identity.subject]
    if len(subject_matches) > 1:
        raise IdentityError
    if subject_matches:
        return subject_matches[0]
    claim_matches = []
    for claim in ("username", "cognito:username"):
        value = identity.claims.get(claim)
        if isinstance(value, str):
            claim_matches.extend(account for account in accounts if account.identity == value)
    unique_matches = {account.name: account for account in claim_matches}
    if len(unique_matches) == 1:
        return next(iter(unique_matches.values()))
    if len(unique_matches) > 1:
        raise IdentityError
    return None
