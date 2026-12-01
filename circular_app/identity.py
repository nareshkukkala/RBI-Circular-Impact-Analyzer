"""Verified hosted identity boundary for Cognito-compatible OIDC tokens."""

from dataclasses import dataclass
from datetime import datetime, timezone
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import time
from typing import Callable
from urllib.request import HTTPRedirectHandler, Request, build_opener


class IdentityError(ValueError):
    """A safe authentication failure that must not be shown to a caller."""

    def __init__(self, outcome="invalid"):
        self.outcome = outcome
        super().__init__(outcome)


@dataclass(frozen=True)
class IdentityConfig:
    provider: str
    issuer: str
    audience: str
    jwks_url: str
    revocation_file: Path


@dataclass(frozen=True)
class VerifiedIdentity:
    """Claims that were verified before they entered the application boundary."""

    issuer: str
    subject: str
    identity_reference: str
    claims: dict


def stable_identity_reference(issuer, subject):
    """Return the non-reversible identity reference used by application state."""
    if not isinstance(issuer, str) or not isinstance(subject, str) or not issuer or not subject:
        raise ValueError("issuer and subject are required")
    return "oidc:" + hashlib.sha256(f"{issuer}|{subject}".encode("utf-8")).hexdigest()[:32]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, msg, headers, newurl):
        return None


def _decode_part(value):
    try:
        if not isinstance(value, str) or not value:
            raise ValueError
        padding = "=" * (-len(value) % 4)
        return base64.b64decode((value + padding).encode("ascii"), altchars=b"-_", validate=True)
    except (ValueError, UnicodeError):
        raise IdentityError from None


def _json_part(value):
    try:
        parsed = json.loads(_decode_part(value).decode("utf-8"))
    except (UnicodeError, ValueError, json.JSONDecodeError):
        raise IdentityError from None
    if not isinstance(parsed, dict):
        raise IdentityError
    return parsed


def _rsa_pkcs1_sha256_verify(signing_input, signature, jwk):
    if not isinstance(jwk, dict) or jwk.get("kty") != "RSA" or jwk.get("alg") != "RS256":
        raise IdentityError
    try:
        modulus = int.from_bytes(_decode_part(jwk["n"]), "big")
        exponent = int.from_bytes(_decode_part(jwk["e"]), "big")
    except (KeyError, TypeError, ValueError):
        raise IdentityError from None
    if modulus.bit_length() < 1024 or modulus.bit_length() > 4096 or exponent < 3 or exponent % 2 == 0 or not isinstance(signature, bytes):
        raise IdentityError
    length = (modulus.bit_length() + 7) // 8
    if len(signature) != length:
        raise IdentityError
    if int.from_bytes(signature, "big") >= modulus:
        raise IdentityError
    encoded = pow(int.from_bytes(signature, "big"), exponent, modulus).to_bytes(length, "big")
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(signing_input).digest()
    expected = b"\x00\x01" + b"\xff" * (length - len(digest_info) - 3) + b"\x00" + digest_info
    if len(expected) != length or not _constant_time_equal(encoded, expected):
        raise IdentityError


def _constant_time_equal(left, right):
    if len(left) != len(right):
        return False
    result = 0
    for first, second in zip(left, right):
        result |= first ^ second
    return result == 0


class RevocationStore:
    """Reload-on-read denylist so deprovisioning takes effect on the next request."""

    def __init__(self, path=None, revoked=None):
        self.path = Path(path) if path is not None else None
        self.revoked = frozenset(revoked or ())

    def _file_values(self):
        if self.path is None:
            return set()
        if not self.path.exists():
            raise IdentityError("unavailable")
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError):
            raise IdentityError from None
        if isinstance(raw, list):
            values = raw
        elif isinstance(raw, dict):
            if set(raw) - {"identities", "subjects", "jti"}:
                raise IdentityError
            values = []
            for key in ("identities", "subjects", "jti"):
                value = raw.get(key, [])
                if not isinstance(value, list):
                    raise IdentityError
                values.extend(value)
        else:
            raise IdentityError
        if not all(isinstance(value, str) and value for value in values):
            raise IdentityError
        return set(values)

    def is_revoked(self, subject, identity_reference, token_id=None):
        values = set(self.revoked) | self._file_values()
        return bool({subject, identity_reference} & values) or bool(token_id and token_id in values)

    def revoke(self, value):
        if self.path is None or not isinstance(value, str) or not value:
            raise IdentityError("unavailable")
        values = self._file_values()
        values.add(value)
        temp_path = None
        try:
            fd, name = tempfile.mkstemp(prefix=f".{self.path.name}-", dir=self.path.parent)
            temp_path = Path(name)
            os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(sorted(values), stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.path)
            temp_path = None
        except OSError:
            raise IdentityError("unavailable") from None
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


class HostedIdentityVerifier:
    """Validate a Cognito OIDC JWT before an account is authorized."""

    def __init__(self, config: IdentityConfig, jwks_loader: Callable[[], dict] | None = None,
                 revocation_store: RevocationStore | None = None, clock=None):
        self.config = config
        self._jwks_loader = jwks_loader or self._load_jwks
        self._jwks = None
        self._jwks_refreshed_at = 0.0
        self._unknown_kids = {}
        self._revocation_store = revocation_store or RevocationStore(config.revocation_file)
        self._clock = clock or time.time

    def _load_jwks(self):
        request = Request(self.config.jwks_url, headers={"Accept": "application/json"})
        try:
            with build_opener(_NoRedirect).open(request, timeout=3) as response:
                raw = response.read(512 * 1024)
            parsed = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError):
            raise IdentityError("unavailable") from None
        if not isinstance(parsed, dict) or not isinstance(parsed.get("keys"), list):
            raise IdentityError
        return parsed

    def _key(self, key_id):
        now = time.monotonic()
        self._unknown_kids = {kid: deadline for kid, deadline in self._unknown_kids.items() if deadline > now}
        if len(self._unknown_kids) > 256:
            self._unknown_kids = dict(list(self._unknown_kids.items())[-128:])
        if self._unknown_kids.get(key_id, 0) > now:
            raise IdentityError("unavailable")
        if self._jwks is None:
            self._jwks = self._jwks_loader()
            self._jwks_refreshed_at = now
        elif now - self._jwks_refreshed_at >= 300:
            self._jwks = self._jwks_loader()
            self._jwks_refreshed_at = now
        keys = self._jwks.get("keys", []) if isinstance(self._jwks, dict) else []
        for key in keys:
            if (isinstance(key, dict) and key.get("kid") == key_id
                    and key.get("kty") == "RSA" and key.get("use", "sig") == "sig"):
                return key
        if now - self._jwks_refreshed_at < 5:
            self._unknown_kids[key_id] = now + 5
            raise IdentityError("unavailable")
        self._jwks = self._jwks_loader()
        self._jwks_refreshed_at = now
        keys = self._jwks.get("keys", []) if isinstance(self._jwks, dict) else []
        for key in keys:
            if (isinstance(key, dict) and key.get("kid") == key_id
                    and key.get("kty") == "RSA" and key.get("use", "sig") == "sig"):
                return key
        self._unknown_kids[key_id] = now + 5
        raise IdentityError("unavailable")

    def verify(self, authorization):
        if not isinstance(authorization, str):
            raise IdentityError("missing")
        parts = authorization.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise IdentityError("missing")
        return self.verify_token(parts[1])

    def verify_token(self, token):
        if not isinstance(token, str) or len(token) > 16_384:
            raise IdentityError
        parts = token.split(".")
        if len(parts) != 3 or any(not part for part in parts):
            raise IdentityError
        header = _json_part(parts[0])
        claims = _json_part(parts[1])
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise IdentityError
        try:
            signing_input = f"{parts[0]}.{parts[1]}".encode("ascii", "strict")
        except UnicodeEncodeError:
            raise IdentityError from None
        signature = _decode_part(parts[2])
        try:
            key = self._key(header["kid"])
        except IdentityError:
            raise
        except Exception:
            raise IdentityError("unavailable") from None
        _rsa_pkcs1_sha256_verify(signing_input, signature, key)

        issuer = claims.get("iss")
        subject = claims.get("sub")
        expiration = claims.get("exp")
        issued_at = claims.get("iat")
        token_use = claims.get("token_use")
        token_id = claims.get("jti")
        if (issuer != self.config.issuer or not isinstance(subject, str) or not subject.strip()
                or not isinstance(token_use, str) or not isinstance(token_id, str) or not token_id.strip()):
            raise IdentityError
        if (isinstance(expiration, bool) or not isinstance(expiration, (int, float)) or not math.isfinite(expiration)
                or isinstance(issued_at, bool) or not isinstance(issued_at, (int, float)) or not math.isfinite(issued_at)):
            raise IdentityError
        now = self._clock()
        if issued_at > now + 60 or expiration <= issued_at or now >= expiration:
            raise IdentityError("expired")
        if token_use not in {"id", "access"}:
            raise IdentityError
        not_before = claims.get("nbf")
        if (not_before is not None and (isinstance(not_before, bool) or not isinstance(not_before, (int, float))
                                        or not math.isfinite(not_before))):
            raise IdentityError
        if not_before is not None and now < not_before:
            raise IdentityError

        if token_use == "id":
            token_audience = claims.get("aud")
            if isinstance(token_audience, list) and not all(isinstance(value, str) for value in token_audience):
                raise IdentityError
            valid_audience = (self.config.audience in token_audience
                              if isinstance(token_audience, list) else token_audience == self.config.audience)
            if isinstance(token_audience, list) and len(token_audience) > 1 and claims.get("azp") != self.config.audience:
                raise IdentityError
        else:
            valid_audience = claims.get("client_id") == self.config.audience
        if not valid_audience:
            raise IdentityError

        identity_reference = stable_identity_reference(issuer, subject)
        if self._revocation_store.is_revoked(subject, identity_reference, token_id):
            raise IdentityError("revoked")
        return VerifiedIdentity(issuer, subject, identity_reference, claims)

    def revoke(self, identity):
        self._revocation_store.revoke(identity.claims["jti"])


def utc_timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
