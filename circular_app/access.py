"""Named local workspace accounts and entity grants."""
from dataclasses import dataclass
from base64 import b64encode
from hmac import compare_digest
import json
import re


@dataclass(frozen=True)
class Account:
    name: str
    role: str
    password: str
    entities: frozenset[str] | None = None

    def permits(self, entity):
        return self.entities is None or entity in self.entities


def configured_accounts(path):
    with path.open(encoding="utf-8") as stream:
        contents = json.load(stream)
    if not isinstance(contents, list) or not contents:
        raise ValueError("Provide a nonempty JSON array of accounts.")
    accounts = []
    used = set()
    for entry in contents:
        if not isinstance(entry, dict):
            raise ValueError("Each account must be a JSON object.")
        name, role, password = (entry.get(key) for key in ("name", "role", "password"))
        entities = entry.get("entities")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", name)
                or name in used or role not in {"analyst", "compliance", "product", "audit"}
                or not isinstance(password, str) or len(password) < 12):
            raise ValueError("Provide unique account names, a valid role, and passwords of at least 12 characters.")
        if entities is not None and (not isinstance(entities, list) or
                                     not all(isinstance(value, str) and value.strip() for value in entities)):
            raise ValueError("Entity grants must be an array of exact entity names or null for workspace-wide access.")
        accounts.append(Account(name, role, password, frozenset(entities) if entities is not None else None))
        used.add(name)
    return accounts


def authenticate(accounts, authorization):
    supplied = authorization.encode("utf-8")
    for account in accounts:
        expected = b"Basic " + b64encode(f"{account.name}:{account.password}".encode())
        if compare_digest(supplied, expected):
            return account
    return None
