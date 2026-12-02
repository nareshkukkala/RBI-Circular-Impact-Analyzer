"""Hosted identity verification and authentication-gate coverage."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from io import BytesIO, StringIO
import hashlib
import importlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults

from circular_app.__main__ import application
from circular_app.access import Account, configured_accounts
from circular_app.config import ConfigurationError, RuntimeConfig
from circular_app.identity import HostedIdentityVerifier, IdentityConfig, IdentityError, RevocationStore
from circular_app.sources import Store
from circular_app.telemetry import configure_logging
from circular_app.workflow import Workflow


MODULUS = 137901789624582035517730207956994580076466480082639809189967069050405867006363002751847455153984613700377794265082371349918681123259500165874484333238236204191301606380836001125641030796522344886623276242097571430932318715585149587568166721540581298408306616125539881216836218410308989351677373075696573484281
PRIVATE_EXPONENT = 63140195633990465535201952334796166506775251656923154162737718250690889898224432359959817916682428297102956688776213697560307375461919548917339081549044861200964069548266241574389210557644457285593982724239372339607739730854407479511277958102605054096248869229319992217334028786787267803247334210255323970173
PUBLIC_EXPONENT = 65537
ISSUER = "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_example"
AUDIENCE = "exampleclient"


def encoded(value):
    return urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def token(claims, algorithm="RS256"):
    header = encoded(json.dumps({"alg": algorithm, "kid": "test-key", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = encoded(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode()
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(signing_input).digest()
    length = (MODULUS.bit_length() + 7) // 8
    encoded_message = b"\x00\x01" + b"\xff" * (length - len(digest_info) - 3) + b"\x00" + digest_info
    signature = pow(int.from_bytes(encoded_message, "big"), PRIVATE_EXPONENT, MODULUS).to_bytes(length, "big")
    return f"{header}.{payload}.{encoded(signature)}"


def claims(**overrides):
    result = {
        "iss": ISSUER,
        "sub": "user-123",
        "aud": AUDIENCE,
        "token_use": "id",
        "exp": time.time() + 600,
        "iat": 900,
        "username": "analyst",
        "jti": "token-123",
    }
    result.update(overrides)
    return result


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = IdentityConfig(
            "cognito", ISSUER, AUDIENCE,
            ISSUER + "/.well-known/jwks.json",
            Path(self.temp.name) / "revoked.json",
        )
        self.jwks = {"keys": [{
            "kid": "test-key", "kty": "RSA", "alg": "RS256", "use": "sig",
            "n": encoded(MODULUS.to_bytes((MODULUS.bit_length() + 7) // 8, "big")),
            "e": encoded(PUBLIC_EXPONENT.to_bytes(3, "big")),
        }]}

    def verifier(self, revoked=(), now=None):
        return HostedIdentityVerifier(
            self.config,
            jwks_loader=lambda: self.jwks,
            revocation_store=RevocationStore(revoked=revoked),
            clock=(lambda: now) if now is not None else None,
        )

    def test_valid_identity_is_verified_and_normalized(self):
        identity = self.verifier(now=1000).verify("Bearer " + token(claims(exp=1600)))
        self.assertEqual(identity.subject, "user-123")
        self.assertRegex(identity.identity_reference, r"^oidc:[0-9a-f]{32}$")
        self.assertEqual(identity.claims["token_use"], "id")

    def test_access_tokens_require_and_accept_client_id(self):
        access = claims(token_use="access", aud=None, client_id=AUDIENCE, exp=1600)
        self.assertEqual(self.verifier(now=1000).verify("Bearer " + token(access)).subject, "user-123")
        for payload in (claims(token_use="access", aud=None, client_id=None, exp=1600),
                        claims(token_use="access", aud=None, client_id="wrong", exp=1600)):
            with self.subTest(payload=payload), self.assertRaises(IdentityError):
                self.verifier(now=1000).verify("Bearer " + token(payload))

    def test_malformed_expired_wrong_scope_and_unsupported_algorithm_fail_closed(self):
        valid = token(claims())
        valid_parts = valid.split(".")
        signature = bytearray(urlsafe_b64decode(valid_parts[2] + "=="))
        signature[0] ^= 1
        bad_signature = ".".join((*valid_parts[:2], encoded(bytes(signature))))
        cases = (
            "Bearer malformed",
            "Bearer " + bad_signature,
            "Bearer " + token(claims(exp=900)),
            "Bearer " + token(claims(iss="https://wrong.example")),
            "Bearer " + token(claims(aud="wrong-client")),
            "Bearer " + token(claims(), algorithm="none"),
        )
        for authorization in cases:
            with self.subTest(authorization=authorization[:24]), self.assertRaises(ValueError):
                self.verifier(now=1000).verify(authorization)

    def test_revocation_denylist_blocks_subject_and_token(self):
        with self.assertRaises(ValueError) as subject_error:
            self.verifier(revoked={"user-123"}, now=1000).verify("Bearer " + token(claims(exp=1600)))
        self.assertEqual(subject_error.exception.outcome, "revoked")
        with self.assertRaises(ValueError) as token_error:
            self.verifier(revoked={"token-123"}, now=1000).verify("Bearer " + token(claims(exp=1600)))
        self.assertEqual(token_error.exception.outcome, "revoked")

    def test_file_denylist_is_reloaded_for_immediate_deprovisioning(self):
        self.config.revocation_file.write_text("[]", encoding="utf-8")
        verifier = HostedIdentityVerifier(
            self.config,
            jwks_loader=lambda: self.jwks,
            clock=lambda: 1000,
        )
        bearer = "Bearer " + token(claims(exp=1600))
        self.assertEqual(verifier.verify(bearer).subject, "user-123")
        self.config.revocation_file.write_text(json.dumps(["user-123"]), encoding="utf-8")
        with self.assertRaises(ValueError) as error:
            verifier.verify(bearer)
        self.assertEqual(error.exception.outcome, "revoked")

    def test_missing_file_and_malformed_claims_fail_closed(self):
        verifier = HostedIdentityVerifier(
            self.config,
            jwks_loader=lambda: self.jwks,
            revocation_store=RevocationStore(self.config.revocation_file),
            clock=lambda: 1000,
        )
        with self.assertRaises(IdentityError) as missing:
            verifier.verify("Bearer " + token(claims(exp=1600)))
        self.assertEqual(missing.exception.outcome, "unavailable")
        cases = (
            claims(exp=float("nan")),
            claims(nbf=float("inf")),
            claims(jti=[]),
            claims(token_use=[]),
            claims(aud=[AUDIENCE, {}]),
            {key: value for key, value in claims().items() if key != "iat"},
        )
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(IdentityError):
                self.verifier(now=1000).verify("Bearer " + token(payload))

    def test_duplicate_hosted_identity_mappings_are_rejected(self):
        accounts = Path(self.temp.name) / "duplicate-accounts.json"
        accounts.write_text(json.dumps([
            {"name": "one", "role": "analyst", "password": "safe-password-123", "identity": "same"},
            {"name": "two", "role": "audit", "password": "safe-password-456", "identity": "same"},
        ]), encoding="utf-8")
        accounts.chmod(0o600)
        with self.assertRaises(ValueError):
            configured_accounts(accounts)

    def test_production_requires_hosted_identity_configuration(self):
        data_dir = Path(self.temp.name) / "data"
        data_dir.mkdir(mode=0o700)
        accounts = Path(self.temp.name) / "accounts.json"
        accounts.write_text("[]", encoding="utf-8")
        accounts.chmod(0o600)
        values = {"RBI_DATA_DIR": str(data_dir), "RBI_ACCOUNTS_FILE": str(accounts), "RBI_ENVIRONMENT": "production"}
        with self.assertRaises(ConfigurationError):
            RuntimeConfig.from_env(values)
        with self.assertRaises(ConfigurationError):
            RuntimeConfig.from_env(dict(values, RBI_ENVIRONMENT="production", RBI_AUTH_MODE="local"))

    def test_production_factory_wires_hosted_identity(self):
        data_dir = Path(self.temp.name) / "factory-data"
        data_dir.mkdir(mode=0o700)
        accounts = Path(self.temp.name) / "factory-accounts.json"
        accounts.write_text(json.dumps([{
            "name": "analyst", "role": "analyst", "password": "safe-password-123", "identity": "user-123",
        }]), encoding="utf-8")
        accounts.chmod(0o600)
        revocation = data_dir / "revoked.json"
        revocation.write_text("[]", encoding="utf-8")
        revocation.chmod(0o600)
        values = {
            "RBI_DATA_DIR": str(data_dir), "RBI_ACCOUNTS_FILE": str(accounts),
            "RBI_ENVIRONMENT": "production", "RBI_AUTH_MODE": "oidc",
            "RBI_SECRET_NAMESPACE": "production", "RBI_SECRET_CONTRACT_VERSION": "1",
            "RBI_SECRET_ROTATION_MODE": "force-new-deployment",
            "RBI_DATABASE_URL": "postgresql://db.example.test:5432/rbi",
            "RBI_ARTIFACT_BUCKET": "rbi-production-artifacts",
            "RBI_ARTIFACT_KMS_KEY_ID": "arn:aws:kms:ap-south-1:111122223333:key/production",
            "RBI_OIDC_PROVIDER": "cognito", "RBI_OIDC_ISSUER": ISSUER,
            "RBI_OIDC_AUDIENCE": AUDIENCE, "RBI_OIDC_REVOCATION_FILE": str(revocation),
        }
        captured = {}
        def factory(*args, **kwargs):
            captured.update(kwargs)
            return "app"
        with patch.dict(os.environ, {
            **values, "RBI_ENVIRONMENT": "test", "RBI_DATABASE_URL": "",
            "RBI_ARTIFACT_BUCKET": "", "RBI_ARTIFACT_KMS_KEY_ID": "",
        }, clear=False):
            wsgi = importlib.import_module("circular_app.wsgi")
            result = wsgi.create_app(values, store_factory=lambda path: object(), application_factory=factory)
        self.assertEqual(result, "app")
        self.assertEqual(captured["auth_mode"], "oidc")
        self.assertIsInstance(captured["identity_verifier"], HostedIdentityVerifier)

    def test_wsgi_gate_maps_verified_identity_and_emits_safe_auth_event(self):
        store = Store(Path(self.temp.name) / "workspace.sqlite3")
        stream = StringIO()
        logger = configure_logging()
        logger.handlers[0].stream = stream
        app = application(
            store, None,
            named_accounts=[Account("analyst", "analyst", "unused", identity="user-123")],
            auth_mode="oidc", identity_verifier=self.verifier(now=1000), logger=logger,
        )
        env = {}
        setup_testing_defaults(env)
        env.update(
            PATH_INFO="/", REQUEST_METHOD="GET", CONTENT_LENGTH="0", CONTENT_TYPE="",
            HTTP_AUTHORIZATION="Bearer " + token(claims(exp=1600)), HTTP_X_REQUEST_ID="identity-1",
            **{"wsgi.input": BytesIO()},
        )
        response = {}
        body = app(env, lambda status, headers: response.update(status=int(status.split()[0]), headers=dict(headers)))
        self.assertEqual(response["status"], 200)
        self.assertNotIn(b"user-123", b"".join(body))
        event = json.loads(next(line for line in stream.getvalue().splitlines() if "authentication.completed" in line))
        self.assertEqual(set(event), {"event", "identity_ref", "outcome", "request_id", "timestamp"})
        self.assertEqual(event["outcome"], "authenticated")
        self.assertEqual(event["request_id"], "identity-1")
        self.assertTrue(event["identity_ref"].startswith("oidc:"))
        self.assertNotIn("user-123", event["identity_ref"])
        self.assertRegex(event["timestamp"], r"^20[0-9]{2}-[0-9]{2}-[0-9]{2}T.*Z$")

    def test_hosted_identity_preserves_entity_grants(self):
        store = Store(Path(self.temp.name) / "scoped.sqlite3")
        flow = Workflow(store)
        base = {
            "source_id": 1, "source_version": 1, "source_digest": "", "source_text": "",
            "product": "UPI", "owner": "owner", "classification": "", "profile": "", "baseline": "",
            "profile_snapshot": None, "baseline_snapshot": None, "obligations": [], "dependencies": [],
            "dates": [], "gaps": [], "stories": [], "state": "Draft", "compliance": None,
            "product_approval": None, "exports": [], "jira": {}, "reviewer": "", "return_reason": "",
        }
        with store.connect() as db:
            flow.insert(db, 1, 1, {**base, "entity": "Payments"}, "analyst", "Created", flow.workspace_key)
            flow.insert(db, 2, 1, {**base, "entity": "Lending"}, "analyst", "Created", flow.workspace_key)
        app = application(
            store, None,
            named_accounts=[Account("analyst", "analyst", "unused", frozenset({"Payments"}), "user-123")],
            auth_mode="oidc", identity_verifier=self.verifier(now=1000), logger=configure_logging(),
        )
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO="/assessments", REQUEST_METHOD="GET", CONTENT_LENGTH="0", CONTENT_TYPE="",
                   HTTP_AUTHORIZATION="Bearer " + token(claims(exp=1600)), **{"wsgi.input": BytesIO()})
        response = {}
        body = b"".join(app(env, lambda status, headers: response.update(status=int(status.split()[0]), headers=dict(headers))))
        self.assertEqual(response["status"], 200)
        self.assertIn(b"Payments", body)
        self.assertNotIn(b"Lending", body)

    def test_invalid_hosted_identity_returns_generic_401_without_token_logging(self):
        stream = StringIO()
        logger = configure_logging()
        logger.handlers[0].stream = stream
        app = application(
            Store(Path(self.temp.name) / "workspace.sqlite3"), None,
            named_accounts=[Account("analyst", "analyst", "unused", identity="user-123")],
            auth_mode="oidc", identity_verifier=self.verifier(now=1000), logger=logger,
        )
        env = {}
        setup_testing_defaults(env)
        raw = "Bearer " + token(claims(exp=900))
        env.update(PATH_INFO="/", REQUEST_METHOD="GET", CONTENT_LENGTH="0", CONTENT_TYPE="",
                   HTTP_AUTHORIZATION=raw, **{"wsgi.input": BytesIO()})
        response = {}
        body = b"".join(app(env, lambda status, headers: response.update(status=int(status.split()[0]), headers=dict(headers))))
        self.assertEqual(response["status"], 401)
        self.assertEqual(response["headers"]["WWW-Authenticate"], "Bearer")
        self.assertIn(b"Authentication required", body)
        self.assertNotIn(raw.encode(), body + stream.getvalue().encode())

    def test_wsgi_denies_unmapped_and_wrong_issuer_tokens_generically(self):
        app = application(
            Store(Path(self.temp.name) / "matrix.sqlite3"), None,
            named_accounts=[Account("analyst", "analyst", "unused", identity="user-123")],
            auth_mode="oidc", identity_verifier=self.verifier(now=1000), logger=configure_logging(),
        )
        for payload in (claims(sub="unmapped"), claims(iss="https://wrong.example")):
            env = {}
            setup_testing_defaults(env)
            raw = "Bearer " + token(payload)
            env.update(PATH_INFO="/", REQUEST_METHOD="GET", CONTENT_LENGTH="0", CONTENT_TYPE="",
                       HTTP_AUTHORIZATION=raw, **{"wsgi.input": BytesIO()})
            response = {}
            body = b"".join(app(env, lambda status, headers: response.update(status=int(status.split()[0]), headers=dict(headers))))
            self.assertEqual(response["status"], 401)
            self.assertEqual(response["headers"]["WWW-Authenticate"], "Bearer")
            self.assertNotIn(raw.encode(), body)

    def test_oidc_logout_revokes_the_current_bearer(self):
        self.config.revocation_file.write_text("[]", encoding="utf-8")
        verifier = HostedIdentityVerifier(
            self.config, jwks_loader=lambda: self.jwks,
            revocation_store=RevocationStore(self.config.revocation_file), clock=lambda: 1000,
        )
        app = application(
            Store(Path(self.temp.name) / "logout.sqlite3"), None,
            named_accounts=[Account("analyst", "analyst", "unused", identity="user-123")],
            auth_mode="oidc", identity_verifier=verifier, logger=configure_logging(),
        )
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO="/logout", REQUEST_METHOD="GET", CONTENT_LENGTH="0", CONTENT_TYPE="",
                   HTTP_AUTHORIZATION="Bearer " + token(claims(exp=1600)), **{"wsgi.input": BytesIO()})
        response = {}
        body = b"".join(app(env, lambda status, headers: response.update(status=int(status.split()[0]), headers=dict(headers))))
        self.assertEqual(response["status"], 401)
        self.assertEqual(response["headers"]["WWW-Authenticate"], "Bearer")
        self.assertIn(b"revoked", body)
        with self.assertRaises(IdentityError) as error:
            verifier.verify("Bearer " + token(claims(exp=1600)))
        self.assertEqual(error.exception.outcome, "revoked")


if __name__ == "__main__":
    unittest.main()
