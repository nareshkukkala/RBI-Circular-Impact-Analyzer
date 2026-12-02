"""Production runtime configuration, probes, correlation, and telemetry tests."""

from base64 import b64encode
from io import BytesIO, StringIO
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from circular_app.__main__ import application
from circular_app.access import Account
from circular_app.config import ConfigurationError, RuntimeConfig
from circular_app.sources import Store
from circular_app.jobs import MemoryQueuePublisher
from circular_app.telemetry import configure_logging, emit


class RuntimeTests(unittest.TestCase):
    def account_json(self):
        return [{"name": "analyst", "role": "analyst", "password": "safe-password-123", "entities": None}]

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = self.temp.name

    def config(self, accounts=None, **extra):
        account_file = Path(self.directory) / "accounts.json"
        account_file.write_text(json.dumps(accounts or self.account_json()), encoding="utf-8")
        account_file.chmod(0o600)
        return {
            "RBI_DATA_DIR": self.directory,
            "RBI_ACCOUNTS_FILE": str(account_file),
            "RBI_ENVIRONMENT": "test",
            "RBI_AUTH_MODE": "local",
            **extra,
        }

    def make_app(self, logger=None, store=None, publisher=None):
        store = store or Store(Path(self.directory) / "workspace.sqlite3")
        return application(
            store,
            "ignored",
            named_accounts=[Account("analyst", "analyst", "safe-password-123")],
            logger=logger or configure_logging(),
            job_publisher=publisher,
        )

    def request(self, app, path, authorization=None, request_id_value=None, method="GET", body=b"", content_type=""):
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO=path, REQUEST_METHOD=method, CONTENT_LENGTH=str(len(body)), CONTENT_TYPE=content_type)
        env["wsgi.input"] = BytesIO(body)
        if authorization:
            env["HTTP_AUTHORIZATION"] = "Basic " + b64encode(authorization.encode()).decode()
        if request_id_value is not None:
            env["HTTP_X_REQUEST_ID"] = request_id_value
        response = {}

        def start(status, headers):
            response.update(status=int(status.split()[0]), headers=dict(headers))

        body = app(env, start)
        return response, b"".join(body)

    def test_jobs_routes_authorize_csrf_and_deduplicate(self):
        publisher = MemoryQueuePublisher()
        store = Store(Path(self.directory) / "workspace.sqlite3")
        source_id, _ = store.save(
            "https://rbi.org.in/jobs", "https://rbi.org.in/jobs", "RBI", "text/html",
            b"<p>Payment providers shall report transactions and retain evidence for review.</p>",
        )
        app = self.make_app(store=store, publisher=publisher)
        auth = "analyst:safe-password-123"
        response, page = self.request(app, "/", authorization=auth)
        self.assertEqual(response["status"], 200)
        token = re.search(rb'name="token" value="([^"]+)"', page).group(1).decode()
        body = urlencode({"token": token, "source_id": source_id, "stage": "extraction", "idempotency_key": "route-job-1"}).encode()
        response, payload = self.request(app, "/jobs", authorization=auth, method="POST", body=body,
                                         content_type="application/x-www-form-urlencoded")
        self.assertEqual(response["status"], 202)
        job = json.loads(payload)["job"]
        response, status = self.request(app, f"/jobs/{job['job_id']}", authorization=auth)
        self.assertEqual(response["status"], 200)
        self.assertNotIn(b"source_digest", status)
        self.assertNotIn(b"source_text", status)
        response, duplicate = self.request(app, "/jobs", authorization=auth, method="POST", body=body,
                                            content_type="application/x-www-form-urlencoded")
        self.assertEqual(response["status"], 200)
        self.assertFalse(json.loads(duplicate)["accepted"])
        bad_body = urlencode({"token": "wrong", "source_id": source_id, "stage": "extraction", "idempotency_key": "route-job-2"}).encode()
        response, _ = self.request(app, "/jobs", authorization=auth, method="POST", body=bad_body,
                                   content_type="application/x-www-form-urlencoded")
        self.assertEqual(response["status"], 403)
        response, _ = self.request(app, "/jobs/job_00000000000000000000000000000000", authorization=auth)
        self.assertEqual(response["status"], 404)

    def test_job_retry_route_is_csrf_protected_and_idempotent(self):
        publisher = MemoryQueuePublisher()
        store = Store(Path(self.directory) / "workspace.sqlite3")
        source_id, _ = store.save(
            "https://rbi.org.in/retry", "https://rbi.org.in/retry", "RBI", "text/html",
            b"<p>Retryable stage evidence.</p>",
        )
        app = self.make_app(store=store, publisher=publisher)
        auth = "analyst:safe-password-123"
        response, page = self.request(app, "/", authorization=auth)
        token = re.search(rb'name="token" value="([^"]+)"', page).group(1).decode()
        body = urlencode({"token": token, "source_id": source_id, "stage": "extraction", "idempotency_key": "route-retry-job"}).encode()
        response, payload = self.request(
            app, "/jobs", authorization=auth, method="POST", body=body,
            content_type="application/x-www-form-urlencoded",
        )
        job = json.loads(payload)["job"]
        with store.connect() as db, db:
            db.execute(
                "UPDATE durable_job SET status='failed', failure_code='stage_failed', next_action='manual_review' WHERE job_id=?",
                (job["job_id"],),
            )
            db.execute(
                "UPDATE durable_job_stage SET status='failed', failure_code='stage_failed' WHERE job_id=?",
                (job["job_id"],),
            )
        retry_body = urlencode({"token": token, "idempotency_key": "route-retry-request"}).encode()
        response, retry_payload = self.request(
            app, f"/jobs/{job['job_id']}/retry", authorization=auth, method="POST",
            body=retry_body, content_type="application/x-www-form-urlencoded",
        )
        self.assertEqual(response["status"], 202)
        self.assertTrue(json.loads(retry_payload)["accepted"])
        response, duplicate = self.request(
            app, f"/jobs/{job['job_id']}/retry", authorization=auth, method="POST",
            body=retry_body, content_type="application/x-www-form-urlencoded",
        )
        self.assertEqual(response["status"], 200)
        self.assertFalse(json.loads(duplicate)["accepted"])
        bad = urlencode({"token": "wrong", "idempotency_key": "route-retry-bad"}).encode()
        response, _ = self.request(
            app, f"/jobs/{job['job_id']}/retry", authorization=auth, method="POST",
            body=bad, content_type="application/x-www-form-urlencoded",
        )
        self.assertEqual(response["status"], 403)

    def test_job_retry_route_denies_entity_scope_without_queue_or_ledger_changes(self):
        publisher = MemoryQueuePublisher()
        store = Store(Path(self.directory) / "workspace.sqlite3")
        source_id, _ = store.save(
            "https://rbi.org.in/retry-scope", "https://rbi.org.in/retry-scope", "RBI", "text/html",
            b"<p>Retry scope evidence.</p>",
        )
        app = application(
            store,
            "ignored",
            named_accounts=[
                Account("analyst", "analyst", "safe-password-123"),
                Account("limited", "analyst", "safe-password-123", frozenset({"bank-b"})),
            ],
            logger=configure_logging(),
            job_publisher=publisher,
        )
        analyst = "analyst:safe-password-123"
        response, page = self.request(app, "/", authorization=analyst)
        token = re.search(rb'name="token" value="([^"]+)"', page).group(1).decode()
        body = urlencode({
            "token": token, "source_id": source_id, "stage": "extraction", "entity": "bank-a",
            "idempotency_key": "route-retry-scope-job",
        }).encode()
        response, payload = self.request(
            app, "/jobs", authorization=analyst, method="POST", body=body,
            content_type="application/x-www-form-urlencoded",
        )
        self.assertEqual(response["status"], 202)
        job = json.loads(payload)["job"]
        with store.connect() as db, db:
            db.execute(
                "UPDATE durable_job SET status='failed', failure_code='stage_failed', next_action='manual_review' WHERE job_id=?",
                (job["job_id"],),
            )
            db.execute(
                "UPDATE durable_job_stage SET status='failed', failure_code='stage_failed' WHERE job_id=?",
                (job["job_id"],),
            )
        retry_body = urlencode({"token": token, "idempotency_key": "route-retry-scope-request"}).encode()
        response, payload = self.request(
            app, f"/jobs/{job['job_id']}/retry", authorization="limited:safe-password-123",
            method="POST", body=retry_body, content_type="application/x-www-form-urlencoded",
        )
        self.assertEqual(response["status"], 404)
        self.assertEqual(json.loads(payload), {"error": "unavailable"})
        self.assertEqual(len(publisher.messages), 1)
        with store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM durable_job_retry").fetchone()[0], 0)

    def test_production_config_requires_absolute_paths_and_valid_retention(self):
        values = self.config(RBI_AUDIT_RETENTION_DAYS="9999")
        self.assertEqual(RuntimeConfig.from_env(values).retention_days, 9999)
        for key, bad in (("RBI_DATA_DIR", "relative"), ("RBI_ACCOUNTS_FILE", "relative.json")):
            with self.assertRaises(ConfigurationError):
                RuntimeConfig.from_env(dict(values, **{key: bad}))
        with self.assertRaises(ConfigurationError):
            RuntimeConfig.from_env(dict(values, RBI_ACCOUNTS_FILE=str(Path(self.directory) / "missing.json")))
        for retention in ("0", "10000", "abc"):
            with self.subTest(retention=retention), self.assertRaises(ConfigurationError):
                RuntimeConfig.from_env(dict(values, RBI_AUDIT_RETENTION_DAYS=retention))
        account_file = Path(values["RBI_ACCOUNTS_FILE"])
        account_file.chmod(0o644)
        with self.assertRaises(ConfigurationError):
            RuntimeConfig.from_env(values)

    def test_production_config_accepts_only_postgresql_database_urls(self):
        values = self.config(RBI_DATABASE_URL="postgresql://db.example.test:5432/rbi")
        self.assertEqual(RuntimeConfig.from_env(values).database_url, values["RBI_DATABASE_URL"])
        for invalid in ("sqlite:///workspace.sqlite3", "postgresql://", "postgresql://db.example.test/bad path"):
            with self.subTest(invalid=invalid), self.assertRaises(ConfigurationError):
                RuntimeConfig.from_env(dict(values, RBI_DATABASE_URL=invalid))

    def test_object_storage_configuration_is_preserved_and_validated(self):
        values = self.config(RBI_ARTIFACT_BUCKET="rbi-staging-artifacts", RBI_ARTIFACT_KMS_KEY_ID="arn:aws:kms:ap-south-1:111122223333:key/test")
        config = RuntimeConfig.from_env(values)
        self.assertEqual(config.artifact_bucket, "rbi-staging-artifacts")
        self.assertEqual(config.artifact_kms_key_id, values["RBI_ARTIFACT_KMS_KEY_ID"])
        with self.assertRaises(ConfigurationError):
            RuntimeConfig.from_env(dict(values, RBI_ARTIFACT_BUCKET="bucket with spaces"))
        with self.assertRaises(ConfigurationError):
            RuntimeConfig.from_env(dict(values, RBI_ARTIFACT_KMS_KEY_ID=""))
        with self.assertRaises(ConfigurationError):
            RuntimeConfig.from_env(dict(values, RBI_ARTIFACT_KMS_KEY_ID="not-an-arn"))

    def test_health_probes_are_unauthenticated_and_safe(self):
        app = self.make_app()
        for path, marker in (("/health/live", b'"ok"'), ("/health/ready", b'"ready"')):
            response, body = self.request(app, path)
            self.assertEqual(response["status"], 200)
            self.assertEqual(response["headers"]["Content-Type"], "application/json; charset=utf-8")
            self.assertEqual(body, b'{"status":' + marker + b'}\n')
            self.assertNotIn(b"workspace", body)
            self.assertNotIn(b"password", body)

    def test_readiness_failure_is_generic_and_unauthenticated(self):
        store = Store(Path(self.directory) / "workspace.sqlite3")
        stream = StringIO()
        logger = configure_logging()
        logger.handlers[0].stream = stream
        app = self.make_app(logger=logger, store=store)
        with patch.object(store, "connect", side_effect=RuntimeError("secret SQL and document text")):
            response, body = self.request(app, "/health/ready")
        self.assertEqual(response["status"], 503)
        self.assertEqual(body, b'{"status":"unavailable"}\n')
        self.assertNotIn(b"secret", body)
        self.assertIn('"event":"readiness.failed"', stream.getvalue())
        self.assertNotIn("secret", stream.getvalue())
        self.assertNotIn("document text", stream.getvalue())
        Path(store.path).unlink()
        response, body = self.request(app, "/health/ready")
        self.assertEqual(response["status"], 503)
        self.assertFalse(Path(store.path).exists())
        self.assertEqual(body, b'{"status":"unavailable"}\n')

    def test_request_id_is_bounded_and_telemetry_redacted(self):
        stream = StringIO()
        logger = configure_logging()
        logger.handlers[0].stream = stream
        app = self.make_app(logger=logger)
        response, _ = self.request(app, "/health/live")
        self.assertRegex(response["headers"]["X-Request-ID"], r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
        generated = json.loads(stream.getvalue().splitlines()[-1])
        self.assertEqual(generated["request_id"], response["headers"]["X-Request-ID"])
        response, _ = self.request(app, "/health/live", request_id_value="known.request-7")
        self.assertEqual(response["headers"]["X-Request-ID"], "known.request-7")
        response, _ = self.request(app, "/", request_id_value="not valid " + "x" * 200)
        generated = response["headers"]["X-Request-ID"]
        self.assertLessEqual(len(generated), 64)
        self.assertRegex(generated, r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
        event = json.loads(stream.getvalue().splitlines()[-1])
        self.assertEqual(event["event"], "request.completed")
        self.assertEqual(event["method"], "GET")
        self.assertEqual(event["route"], "/")
        self.assertEqual(event["status"], 401)
        self.assertEqual(event["actor_outcome"], "rejected")
        self.assertIsInstance(event["duration_ms"], (float, int))
        self.assertNotIn("body", event)
        self.assertNotIn("document", stream.getvalue().lower())
        self.assertNotIn("password", stream.getvalue().lower())
        emit(logger, "future.event", secret="must-not-log", outcome="safe")
        self.assertNotIn("must-not-log", stream.getvalue())
        response, _ = self.request(app, "/password-secret")
        self.assertEqual(response["status"], 401)
        self.assertNotIn("password-secret", stream.getvalue())
        self.assertEqual(json.loads(stream.getvalue().splitlines()[-1])["route"], "/unmatched")
        response, _ = self.request(app, "/", authorization="analyst:safe-password-123", request_id_value="auth-1")
        self.assertEqual(response["headers"]["X-Request-ID"], "auth-1")
        authenticated = json.loads(stream.getvalue().splitlines()[-1])
        self.assertEqual(authenticated["actor_outcome"], "authenticated")

    def test_unhandled_request_errors_keep_correlation_and_safe_telemetry(self):
        stream = StringIO()
        logger = configure_logging()
        logger.handlers[0].stream = stream
        store = Store(Path(self.directory) / "workspace.sqlite3")
        app = self.make_app(logger=logger, store=store)
        with patch.object(store, "list", side_effect=RuntimeError("document secret")):
            response, body = self.request(app, "/", authorization="analyst:safe-password-123",
                                          request_id_value="error-1")
        self.assertEqual(response["status"], 500)
        self.assertEqual(response["headers"]["X-Request-ID"], "error-1")
        self.assertEqual(body, b"Internal server error.\n")
        self.assertNotIn("document secret", stream.getvalue())
        self.assertEqual(json.loads(stream.getvalue().splitlines()[-1])["status"], 500)

    def test_production_wsgi_import_fails_closed_for_invalid_accounts(self):
        values = self.config(accounts=[{"name": "bad", "role": "analyst", "password": "short"}])
        environment = os.environ.copy()
        environment.update(values)
        result = subprocess.run(
            [sys.executable, "-c", "import circular_app.wsgi"],
            cwd=Path(__file__).parent.parent, env=environment,
            capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("short", result.stdout + result.stderr)

    def test_production_factory_loads_accounts_and_rejects_invalid_entries(self):
        values = self.config()
        with patch.dict("os.environ", values, clear=False):
            wsgi = importlib.reload(importlib.import_module("circular_app.wsgi"))
        self.assertIsNotNone(wsgi.app)
        self.assertTrue((Path(self.directory) / "workspace.sqlite3").exists())
        invalid = self.config(accounts=[{"name": "bad", "role": "analyst", "password": "short"}])
        with self.assertRaises(ConfigurationError) as error:
            wsgi.create_app(invalid)
        self.assertNotIn("short", str(error.exception))


if __name__ == "__main__":
    unittest.main()
