"""Durable, workspace-scoped processing jobs and their queue boundary.

Queue messages deliberately contain only opaque identifiers.  The database is
the source of truth for authorization facts, input pins, stage state, leases,
and safe outcomes.
"""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import re
from secrets import token_hex

from .authorization import AuthorizationContext, AuthorizationDenied, BackgroundAuthorizationEnvelope, require_context
from .access import Account, account_for_identity, configured_accounts
from .model_provider import TEMPLATE_VERSION
from .sources import IntakeError
from .telemetry import emit, lifecycle_measurements
from .workflow import Workflow


STAGES = ("extraction", "ocr", "model_proposal")
STAGE_ALIASES = {"extract": "extraction", "pdf_extract": "extraction", "model": "model_proposal", "proposal": "model_proposal"}
JOB_ID = re.compile(r"job_[a-f0-9]{32}\Z")
RUN_ID = re.compile(r"run_[a-f0-9]{32}\Z")
PARSE_RESULT_ID = re.compile(r"parse_[a-f0-9]{32}\Z")
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
RETRY_FAILURES = frozenset({"queue_publication_failed", "stage_failed", "provider_in_progress"})


class JobError(RuntimeError):
    """A safe durable-job failure with no document or credential payload."""

    def __init__(self, message="The processing job could not be completed.", code="job_failed", retryable=False):
        self.code = code
        self.retryable = retryable
        super().__init__(message)


class QueuePublicationError(JobError):
    def __init__(self):
        super().__init__("The processing queue is temporarily unavailable.", "queue_publication_failed", True)


class MemoryQueuePublisher:
    """Small reference publisher used by local callers and unit tests."""

    def __init__(self):
        self.messages = []

    def publish(self, message):
        self.messages.append(dict(message))


class SQSQueuePublisher:
    """Provider boundary for the staging queue; boto3 remains optional locally."""

    def __init__(self, queue_url, client=None):
        self.queue_url = queue_url
        self.client = client

    def publish(self, message):
        if self.client is None:
            try:
                import boto3
                self.client = boto3.client("sqs")
            except Exception as exc:
                raise QueuePublicationError from exc
        try:
            self.client.send_message(QueueUrl=self.queue_url, MessageBody=json.dumps(message, sort_keys=True))
        except Exception as exc:
            raise QueuePublicationError from exc


def publisher_from_env(env=None):
    env = os.environ if env is None else env
    queue_url = env.get("RBI_STAGING_QUEUE_URL") or env.get("RBI_PROCESSING_QUEUE_URL")
    if queue_url:
        return SQSQueuePublisher(queue_url)
    if env.get("RBI_ENVIRONMENT") in {"staging", "production"} or env.get("RBI_PROCESS_ROLE") == "worker":
        raise JobError("The processing queue is not configured.", "queue_unavailable")
    return MemoryQueuePublisher()


def _now(clock=None):
    value = clock() if clock else datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).replace(microsecond=0)


def _stamp(value):
    if isinstance(value, str):
        return value
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return value.isoformat().replace("+00:00", "Z")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) if value is not None else None


def _decoded(value, expected_type=None):
    if value is None:
        return None
    try:
        result = json.loads(value)
        if expected_type is not None and not isinstance(result, expected_type):
            raise ValueError
        return result
    except (TypeError, ValueError, UnicodeError) as exc:
        raise JobError(code="stale_input") from exc


def _stage(value):
    if not isinstance(value, str):
        raise JobError("The processing stage is invalid.", "invalid_message")
    value = STAGE_ALIASES.get(value, value)
    if value not in STAGES:
        raise JobError("Choose a supported processing stage.", "unsupported_stage")
    return value


def _version(value, default):
    value = value or default
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise JobError("The processing configuration is invalid.", "invalid_configuration")
    return value


def _safe_status(row, stages, next_run_id=None):
    current_stage = next((item for item in stages if item["stage"] == row["current_stage"]), None)
    job_measurements = lifecycle_measurements(dict(row), dict(current_stage) if current_stage else None)
    return {
        "job_id": row["job_id"],
        "run_id": row["run_id"],
        "parent_job_id": row["parent_job_id"],
        "next_run_id": next_run_id,
        "status": row["status"],
        "stage": row["current_stage"],
        "progress": max(0, min(100, int(row["progress"]))),
        "created_at": _stamp(row["created_at"]) if row["created_at"] is not None else None,
        "queued_at": _stamp(row["queued_at"]) if row["queued_at"] is not None else None,
        "started_at": _stamp(row["started_at"]) if row["started_at"] is not None else None,
        "completed_at": _stamp(row["completed_at"]) if row["completed_at"] is not None else None,
        "failure_code": row["failure_code"],
        "outcome": row["outcome_code"],
        "validation_state": row["validation_state"],
        "blocker_code": row["blocker_code"],
        "retry_count": int(row["retry_count"]),
        "next_action": row["next_action"],
        **job_measurements,
        "stages": [
            {"stage": item["stage"], "status": item["status"], "progress": max(0, min(100, int(item["progress"]))),
             "attempts": int(item["attempts"]), "retry_count": int(item["retry_count"]),
             "started_at": _stamp(item["started_at"]) if item["started_at"] is not None else None,
             "completed_at": _stamp(item["completed_at"]) if item["completed_at"] is not None else None,
             "failure_code": item["failure_code"], "outcome": item["outcome_code"],
             **lifecycle_measurements(dict(row), dict(item))}
            for item in stages
        ],
    }


class DurableJobService:
    def __init__(self, store, publisher=None, env=None, clock=None, lease_seconds=300, logger=None):
        self.store = store
        self.publisher = publisher or publisher_from_env(env)
        self.env = os.environ if env is None else env
        self.clock = clock
        self.lease_seconds = max(30, min(int(lease_seconds), 3600))
        self.logger = logger

    def _telemetry(self, event, job_id, run_id=None, stage=None, progress=None, retry_count=None, outcome=None, code=None, correlation_id=None):
        measurements = {}
        job_values = {}
        try:
            with closing(self.store.connect()) as db:
                job = db.execute("SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?", (self.store.workspace_key, job_id)).fetchone()
                stage_row = db.execute("SELECT * FROM durable_job_stage WHERE job_id=? AND stage=?", (job_id, stage)).fetchone() if stage else None
            if job:
                job_values = dict(job)
                measurements = lifecycle_measurements(dict(job), dict(stage_row) if stage_row else None)
        except Exception:
            measurements = {"measurement_error": "measurement_unavailable"}
        emit(self.logger, f"job.{event}", job_id=job_id, run_id=run_id or job_values.get("run_id"),
             stage=stage or job_values.get("current_stage"), progress=progress,
             retry_count=retry_count if retry_count is not None else job_values.get("retry_count"),
             outcome=outcome, failure_code=code, correlation_id=correlation_id or job_values.get("correlation_id"),
             **measurements)

    def _fingerprint(self, **values):
        return sha256(_json(values).encode("utf-8")).hexdigest()

    def _local_context(self, envelope):
        account_file = self.env.get("RBI_ACCOUNTS_FILE")
        if account_file:
            try:
                accounts = configured_accounts(account_file)
            except (OSError, TypeError, ValueError, UnicodeError):
                raise AuthorizationDenied("authorization_denied") from None
            name = envelope.identity_ref.removeprefix("local:")
            account = next((item for item in accounts if item.name == name), None)
            if account is None:
                raise AuthorizationDenied("authorization_denied")
            return require_context(
                AuthorizationContext(f"local:{account.name}", "local", self.store.workspace_key,
                                     account.role, account.entities, entity=envelope.entity,
                                     revision=envelope.revision, request_id=envelope.request_id),
                self.store, entity=envelope.entity, revision=envelope.revision, roles={account.role},
            )
        if self.env.get("RBI_ALLOW_LOCAL_WORKER") == "1":
            return AuthorizationContext(envelope.identity_ref, envelope.issuer, envelope.workspace_key,
                                        envelope.role, entity=envelope.entity, revision=envelope.revision,
                                        membership_version=envelope.membership_version, request_id=envelope.request_id)
        raise AuthorizationDenied("authorization_denied")

    def _audit(self, db, workspace_key, job_id, run_id, stage, event, key, progress=None, code=None, created_at=None):
        if created_at is None:
            return db.execute(
                "INSERT OR IGNORE INTO durable_job_audit (workspace_key,job_id,run_id,stage,event,idempotency_key,progress,code) VALUES (?,?,?,?,?,?,?,?)",
                (workspace_key, job_id, run_id, stage, event, key, progress, code),
            )
        return db.execute(
            "INSERT OR IGNORE INTO durable_job_audit (workspace_key,job_id,run_id,stage,event,idempotency_key,progress,code,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (workspace_key, job_id, run_id, stage, event, key, progress, code, created_at),
        )

    def _message(self, row):
        return {"job_id": row["job_id"], "run_id": row["run_id"], "workspace_key": row["workspace_key"],
                "stage": row["stage"], "idempotency_key": row["idempotency_key"]}

    def submit(self, source_id, stage, context=None, *, assessment=None, assessment_revision=None,
               source_version=None, source_digest=None, idempotency_key=None, entity=None,
               profile_snapshot=None, baseline_snapshot=None, parser_version=None,
               model_version=None, template_version=None, configuration_version=None,
               parse_result_id=None, max_retries=3, correlation_id=None):
        stage = _stage(stage)
        if not isinstance(idempotency_key, str) or not KEY.fullmatch(idempotency_key):
            raise JobError("A bounded idempotency key is required.", "invalid_idempotency_key")
        if not isinstance(source_id, int) or isinstance(source_id, bool) or source_id < 1:
            raise JobError("The pinned source is invalid.", "stale_input")
        try:
            max_retries = int(max_retries)
        except (TypeError, ValueError):
            raise JobError("The retry limit is invalid.", "invalid_configuration") from None
        if not 0 <= max_retries <= 10:
            raise JobError("The retry limit is invalid.", "invalid_configuration")
        if assessment is not None and (not isinstance(assessment, int) or isinstance(assessment, bool) or assessment < 1):
            raise JobError(code="stale_input")
        if assessment_revision is not None and (not isinstance(assessment_revision, int) or isinstance(assessment_revision, bool) or assessment_revision < 1):
            raise JobError(code="stale_input")
        if source_version is not None and (not isinstance(source_version, int) or isinstance(source_version, bool) or source_version < 1):
            raise JobError(code="stale_input")
        if source_digest is not None and (not isinstance(source_digest, str) or not re.fullmatch(r"[a-f0-9]{64}", source_digest)):
            raise JobError(code="stale_input")
        if entity is not None and (not isinstance(entity, str) or len(entity) > 300):
            raise JobError(code="invalid_scope")
        current = require_context(context, self.store, entity=entity, revision=assessment_revision)
        if current.role == "audit":
            raise AuthorizationDenied("role_denied")
        if stage == "model_proposal" and current.role != "analyst":
            raise AuthorizationDenied("role_denied")
        with closing(self.store.connect()) as db:
            source = db.execute("SELECT id, version, digest, parse_result_id FROM source WHERE workspace_key=? AND id=?", (self.store.workspace_key, source_id)).fetchone()
            if not source:
                raise JobError(code="stale_input")
            if source_version is not None and int(source_version) != int(source["version"]):
                raise JobError(code="stale_input")
            if source_digest is not None and source_digest != source["digest"]:
                raise JobError(code="stale_input")
            if parse_result_id is not None and (not isinstance(parse_result_id, str) or not PARSE_RESULT_ID.fullmatch(parse_result_id)):
                raise JobError(code="stale_input")
            if parse_result_id is not None and parse_result_id != source["parse_result_id"]:
                raise JobError(code="stale_input")
            assessment_row = None
            assessment_data = None
            if assessment is not None:
                if not isinstance(assessment_revision, int) or assessment_revision < 1:
                    raise JobError(code="stale_input")
                assessment_row = db.execute(
                    "SELECT * FROM assessment_revision WHERE workspace_key=? AND assessment=? AND revision=?",
                    (self.store.workspace_key, int(assessment), assessment_revision),
                ).fetchone()
                if not assessment_row:
                    raise JobError(code="stale_input")
                assessment_data = _decoded(assessment_row["payload"], dict)
                if (assessment_data.get("source_id") != source_id or assessment_data.get("source_version") != source["version"]
                        or assessment_data.get("source_digest") != source["digest"]
                        or assessment_data.get("parse_result_id") != source["parse_result_id"]):
                    raise JobError(code="stale_input")
                entity = entity or assessment_data.get("entity")
                if not current.permits(entity):
                    raise AuthorizationDenied("scope_denied")
                profile_snapshot = assessment_data.get("profile_snapshot")
                baseline_snapshot = assessment_data.get("baseline_snapshot")
            entity = entity or current.entity or ""
            if not isinstance(entity, str) or len(entity) > 300 or any(ord(char) < 32 for char in entity):
                raise JobError("The job scope is invalid.", "invalid_scope")
            envelope = current.envelope("processing_job", entity=entity or None, revision=assessment_revision,
                                        request_id=correlation_id or current.request_id).as_dict()
            parser_version = _version(parser_version, self.env.get("RBI_PARSER_VERSION", "parser-v1"))
            model_version = _version(model_version, self.env.get("RBI_MODEL_NAME", "extractive"))
            template_version = _version(template_version, self.env.get("RBI_TEMPLATE_VERSION", TEMPLATE_VERSION))
            configuration_version = _version(configuration_version, self.env.get("RBI_PROCESS_CONFIGURATION_VERSION", "processing-v1"))
            if stage == "model_proposal" and assessment is None:
                raise JobError("Model proposals require a pinned assessment revision.", "stale_input")
            if stage == "model_proposal" and source["parse_result_id"] is None:
                raise JobError("Model proposals require a pinned parse result.", "stale_input")
            if not isinstance(profile_snapshot, (dict, type(None))) or not isinstance(baseline_snapshot, (dict, type(None))):
                raise JobError(code="stale_input")
            fingerprint = self._fingerprint(
                stage=stage, source_id=source_id, source_version=source["version"], source_digest=source["digest"],
                parse_result_id=source["parse_result_id"],
                assessment=assessment, assessment_revision=assessment_revision, entity=entity,
                profile_snapshot=profile_snapshot, baseline_snapshot=baseline_snapshot,
                parser_version=parser_version, model_version=model_version,
                template_version=template_version, configuration_version=configuration_version,
                max_retries=max_retries,
            )
            job_id, run_id = f"job_{token_hex(16)}", f"run_{token_hex(16)}"
            now = _stamp(_now(self.clock))
            republish = False
            created = False
            try:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    prior = db.execute("SELECT * FROM durable_job WHERE workspace_key=? AND idempotency_key=?",
                                       (self.store.workspace_key, idempotency_key)).fetchone()
                    if prior:
                        if prior["request_fingerprint"] != fingerprint:
                            raise JobError("The idempotency key is already bound to a different request.", "idempotency_conflict")
                        if prior["status"] == "failed" and prior["failure_code"] == "queue_publication_failed":
                            db.execute("UPDATE durable_job SET status='queued', completed_at=NULL, failure_code=NULL, outcome_code=NULL, progress=0, next_action='worker_execution' WHERE job_id=? AND run_id=? AND status='failed'",
                                       (prior["job_id"], prior["run_id"]))
                            db.execute("UPDATE durable_job_stage SET status='queued', completed_at=NULL, failure_code=NULL, outcome_code=NULL, progress=0 WHERE job_id=? AND stage=? AND run_id=? AND status='failed'",
                                       (prior["job_id"], prior["stage"], prior["run_id"]))
                            self._audit(db, self.store.workspace_key, prior["job_id"], prior["run_id"], prior["stage"], "queue_republished", f"republish:{prior['job_id']}:{prior['run_id']}")
                            row = db.execute("SELECT * FROM durable_job WHERE job_id=?", (prior["job_id"],)).fetchone()
                            job_id, run_id, stage = prior["job_id"], prior["run_id"], prior["stage"]
                            republish = True
                        else:
                            stages = db.execute("SELECT * FROM durable_job_stage WHERE job_id=? ORDER BY ordinal", (prior["job_id"],)).fetchall()
                            return _safe_status(prior, stages), False
                    else:
                        created = True
                        db.execute(
                            """INSERT INTO durable_job
                               (job_id,workspace_key,run_id,parent_job_id,idempotency_key,request_fingerprint,envelope,entity,stage,source_id,source_version,source_digest,parse_result_id,
                                assessment,assessment_revision,profile_snapshot,baseline_snapshot,parser_version,model_version,template_version,
                                configuration_version,validation_state,blocker_code,status,current_stage,progress,retry_count,max_retries,created_at,queued_at,next_action,correlation_id)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (job_id, self.store.workspace_key, run_id, None, idempotency_key, fingerprint, _json(envelope), entity, stage,
                             source_id, source["version"], source["digest"], source["parse_result_id"], assessment, assessment_revision,
                             _json(profile_snapshot), _json(baseline_snapshot), parser_version, model_version, template_version,
                             configuration_version, "not_run", None, "queued", stage, 0, 0, max_retries, now, now, "worker_execution", correlation_id or current.request_id or token_hex(8)),
                        )
                        stage_key = f"{job_id}:{stage}:{run_id}"
                        db.execute(
                            "INSERT INTO durable_job_stage (job_id,stage,run_id,ordinal,status,idempotency_key) VALUES (?,?,?,?,?,?)",
                            (job_id, stage, run_id, 1, "queued", stage_key),
                        )
                        self._audit(db, self.store.workspace_key, job_id, run_id, stage, "job_accepted", f"accepted:{job_id}:{run_id}")
                        row = db.execute("SELECT * FROM durable_job WHERE job_id=?", (job_id,)).fetchone()
            except Exception as exc:
                if isinstance(exc, JobError):
                    raise
                raise JobError(code="job_rejected") from exc
        if not created and not republish:
            return self.status(job_id, current), False
        try:
            self.publisher.publish(self._message(row))
        except JobError:
            self._fail_publication(job_id, run_id, stage)
            raise
        except Exception as exc:
            self._fail_publication(job_id, run_id, stage)
            raise QueuePublicationError from exc
        self._telemetry("accepted", job_id, run_id, stage, progress=0, correlation_id=row["correlation_id"])
        return self.status(job_id, current), True

    def _fail_publication(self, job_id, run_id, stage):
        now = _stamp(_now(self.clock))
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE durable_job SET status='failed', completed_at=?, failure_code='queue_publication_failed', next_action='retry_submission' WHERE job_id=? AND run_id=? AND status='queued'",
                       (now, job_id, run_id))
            db.execute("UPDATE durable_job_stage SET status='failed', completed_at=?, failure_code='queue_publication_failed' WHERE job_id=? AND stage=? AND run_id=? AND status='queued'",
                       (now, job_id, stage, run_id))
            self._audit(db, self.store.workspace_key, job_id, run_id, stage, "job_failed", f"queue-failed:{job_id}:{run_id}", code="queue_publication_failed")
        self._telemetry("failed", job_id, run_id, stage, outcome="failed", code="queue_publication_failed")

    def status(self, job_id, context=None):
        if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
            raise AuthorizationDenied("access_denied")
        with closing(self.store.connect()) as db:
            row = db.execute("SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?", (self.store.workspace_key, job_id)).fetchone()
            if not row:
                raise AuthorizationDenied("access_denied")
            current = require_context(context, self.store, entity=row["entity"] or None, revision=row["assessment_revision"])
            stages = db.execute("SELECT * FROM durable_job_stage WHERE job_id=? ORDER BY ordinal", (job_id,)).fetchall()
            child = db.execute(
                "SELECT job_id FROM durable_job WHERE workspace_key=? AND parent_job_id=? ORDER BY created_at, job_id LIMIT 1",
                (self.store.workspace_key, job_id),
            ).fetchone()
        return _safe_status(row, stages, child["job_id"] if child else None)

    def _processing_configuration(self, overrides=None):
        overrides = overrides or {}
        return {
            "parser_version": _version(overrides.get("parser_version"), self.env.get("RBI_PARSER_VERSION", "parser-v1")),
            "model_version": _version(overrides.get("model_version"), self.env.get("RBI_MODEL_NAME", "extractive")),
            "template_version": _version(overrides.get("template_version"), self.env.get("RBI_TEMPLATE_VERSION", TEMPLATE_VERSION)),
            "configuration_version": _version(overrides.get("configuration_version"), self.env.get("RBI_PROCESS_CONFIGURATION_VERSION", "processing-v1")),
        }

    def retry(self, job_id, context=None, *, idempotency_key=None, stage=None,
              assessment_revision=None, source_version=None, source_digest=None,
              parse_result_id=None,
              parser_version=None, model_version=None, template_version=None,
              configuration_version=None, correlation_id=None):
        """Authorize and queue one failed-stage retry without mutating prior history."""
        if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
            raise AuthorizationDenied("access_denied")
        if not isinstance(idempotency_key, str) or not KEY.fullmatch(idempotency_key):
            raise JobError("A bounded retry idempotency key is required.", "invalid_idempotency_key")
        if assessment_revision is not None and (not isinstance(assessment_revision, int)
                                                 or isinstance(assessment_revision, bool)
                                                 or assessment_revision < 1):
            raise JobError(code="stale_input")
        if source_version is not None and (not isinstance(source_version, int)
                                           or isinstance(source_version, bool)
                                           or source_version < 1):
            raise JobError(code="stale_input")
        if source_digest is not None and (not isinstance(source_digest, str)
                                          or not re.fullmatch(r"[a-f0-9]{64}", source_digest)):
            raise JobError(code="stale_input")
        if parse_result_id is not None and (not isinstance(parse_result_id, str)
                                            or not PARSE_RESULT_ID.fullmatch(parse_result_id)):
            raise JobError(code="stale_input")
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?",
                (self.store.workspace_key, job_id),
            ).fetchone()
            if not row:
                raise AuthorizationDenied("access_denied")
            current = require_context(
                context, self.store, entity=row["entity"] or None,
                revision=row["assessment_revision"],
            )
            requested_stage = _stage(stage or row["current_stage"])
            stage_row = db.execute(
                "SELECT * FROM durable_job_stage WHERE job_id=? AND stage=?",
                (job_id, requested_stage),
            ).fetchone()
            if not stage_row or requested_stage != row["current_stage"]:
                raise JobError("The requested stage cannot be retried.", "retry_conflict")
            if current.role == "audit" or (requested_stage == "model_proposal" and current.role != "analyst"):
                raise AuthorizationDenied("role_denied")

            request_fingerprint = self._fingerprint(
                operation="retry",
                job_id=job_id,
                stage=requested_stage,
                assessment_revision=assessment_revision,
                source_version=source_version,
                source_digest=source_digest,
                parse_result_id=parse_result_id,
                parser_version=parser_version,
                model_version=model_version,
                template_version=template_version,
                configuration_version=configuration_version,
            )
            replay_publish = None
            replay_job_id = None
            with db:
                db.execute("BEGIN IMMEDIATE")
                prior_request = db.execute(
                    "SELECT * FROM durable_job_retry WHERE workspace_key=? AND request_key=?",
                    (self.store.workspace_key, idempotency_key),
                ).fetchone()
                if prior_request:
                    if (prior_request["request_fingerprint"] != request_fingerprint
                            or prior_request["prior_job_id"] != job_id
                            or prior_request["stage"] != requested_stage):
                        raise JobError("The retry idempotency key is already bound to a different request.", "idempotency_conflict")
                    result = db.execute(
                        "SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?",
                        (self.store.workspace_key, prior_request["result_job_id"]),
                    ).fetchone()
                    if not result:
                        raise JobError(code="retry_conflict")
                    result_stage = db.execute(
                        "SELECT * FROM durable_job_stage WHERE job_id=? AND stage=?",
                        (result["job_id"], prior_request["stage"]),
                    ).fetchone()
                    if (result["status"] == "failed"
                            and result["failure_code"] == "queue_publication_failed"
                            and result_stage is not None
                            and result_stage["failure_code"] == "queue_publication_failed"):
                        db.execute(
                            """UPDATE durable_job
                               SET status='queued', completed_at=NULL, failure_code=NULL,
                                   outcome_code=NULL, progress=0, next_action='worker_execution'
                               WHERE workspace_key=? AND job_id=? AND status='failed'
                                 AND failure_code='queue_publication_failed'""",
                            (self.store.workspace_key, result["job_id"]),
                        )
                        db.execute(
                            """UPDATE durable_job_stage
                               SET status='queued', completed_at=NULL, failure_code=NULL,
                                   outcome_code=NULL, progress=0
                               WHERE job_id=? AND stage=? AND status='failed'
                                 AND failure_code='queue_publication_failed'""",
                            (result["job_id"], prior_request["stage"]),
                        )
                        self._audit(
                            db, self.store.workspace_key, result["job_id"], result["run_id"],
                            prior_request["stage"], "queue_republished",
                            f"{self.store.workspace_key}:republish:{sha256(idempotency_key.encode('utf-8')).hexdigest()}",
                        )
                        replay_publish = db.execute(
                            "SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?",
                            (self.store.workspace_key, result["job_id"]),
                        ).fetchone()
                        replay_job_id = result["job_id"]
                    else:
                        stages = db.execute(
                            "SELECT * FROM durable_job_stage WHERE job_id=? ORDER BY ordinal",
                            (result["job_id"],),
                        ).fetchall()
                        child = db.execute(
                            "SELECT job_id FROM durable_job WHERE workspace_key=? AND parent_job_id=? ORDER BY created_at, job_id LIMIT 1",
                            (self.store.workspace_key, result["job_id"]),
                        ).fetchone()
                        return _safe_status(result, stages, child["job_id"] if child else None), False
            if replay_publish is not None:
                try:
                    self.publisher.publish(self._message(replay_publish))
                except JobError:
                    self._fail_publication(replay_job_id, replay_publish["run_id"], requested_stage)
                    raise
                except Exception as exc:
                    self._fail_publication(replay_job_id, replay_publish["run_id"], requested_stage)
                    raise QueuePublicationError from exc
                self._telemetry("retry_republished", replay_job_id, replay_publish["run_id"], requested_stage,
                                retry_count=replay_publish["retry_count"], outcome="same_run",
                                correlation_id=replay_publish["correlation_id"])
                return self.status(replay_job_id, current), True
            current_source = db.execute(
                "SELECT id, version, digest, parse_result_id FROM source WHERE workspace_key=? AND id=?",
                (self.store.workspace_key, row["source_id"]),
            ).fetchone()
            if not current_source:
                raise JobError(code="stale_input")
            source_changed = (
                current_source["version"] != row["source_version"]
                or current_source["digest"] != row["source_digest"]
                or current_source["parse_result_id"] != row["parse_result_id"]
            )
            if source_changed:
                if (source_version is None or source_digest is None
                        or (current_source["parse_result_id"] != row["parse_result_id"] and parse_result_id is None)):
                    raise JobError(code="stale_input")
                if (source_version != current_source["version"] or source_digest != current_source["digest"]
                        or (parse_result_id is not None and parse_result_id != current_source["parse_result_id"])):
                    raise JobError(code="stale_input")
            elif ((source_version is not None and source_version != row["source_version"])
                or (source_digest is not None and source_digest != row["source_digest"])
                or (parse_result_id is not None and parse_result_id != row["parse_result_id"])):
                raise JobError(code="stale_input")

            target_assessment_revision = row["assessment_revision"]
            target_profile = _decoded(row["profile_snapshot"], dict) if row["profile_snapshot"] is not None else None
            target_baseline = _decoded(row["baseline_snapshot"], dict) if row["baseline_snapshot"] is not None else None
            assessment_data = None
            if row["assessment"] is not None:
                latest = db.execute(
                    "SELECT * FROM assessment_revision WHERE workspace_key=? AND assessment=? ORDER BY revision DESC LIMIT 1",
                    (self.store.workspace_key, row["assessment"]),
                ).fetchone()
                if not latest:
                    raise JobError(code="stale_input")
                requested_revision = assessment_revision if assessment_revision is not None else row["assessment_revision"]
                if latest["revision"] != row["assessment_revision"] or requested_revision != row["assessment_revision"]:
                    raise JobError(code="stale_input")
                assessment_row = latest
                assessment_data = _decoded(assessment_row["payload"], dict)
                target_assessment_revision = assessment_row["revision"]
                if (assessment_data.get("source_id") != row["source_id"]
                        or assessment_data.get("source_version") != current_source["version"]
                        or assessment_data.get("source_digest") != current_source["digest"]
                        or assessment_data.get("parse_result_id") != current_source["parse_result_id"]
                        or assessment_data.get("entity") != row["entity"]):
                    raise JobError(code="stale_input")
                target_profile = assessment_data.get("profile_snapshot")
                target_baseline = assessment_data.get("baseline_snapshot")
            elif assessment_revision is not None:
                raise JobError(code="stale_input")

            runtime_configuration = self._processing_configuration()
            supplied_configuration = {
                "parser_version": parser_version,
                "model_version": model_version,
                "template_version": template_version,
                "configuration_version": configuration_version,
            }
            if any(value is not None and value != runtime_configuration[key] for key, value in supplied_configuration.items()):
                raise JobError(code="stale_input")
            configuration = runtime_configuration
            configuration_changed = any(row[key] != value for key, value in configuration.items())
            material_changed = source_changed
            recoverable_interrupted = (
                stage_row["status"] == "running"
                and stage_row["lease_expires_at"] is not None
                and stage_row["lease_expires_at"] <= _stamp(_now(self.clock))
            )
            if row["status"] == "completed" or stage_row["status"] == "completed":
                raise JobError("The processing stage is already complete.", "retry_conflict")
            if not (row["status"] in {"failed", "blocked"} or recoverable_interrupted):
                raise JobError("The processing stage is not retryable.", "retry_conflict")
            if (row["status"] == "failed" and row["failure_code"] not in RETRY_FAILURES
                    and row["failure_code"] not in {"stale_input", "authorization_denied", "scope_denied", "stale_access"}):
                raise JobError("The processing stage is not retryable.", "retry_conflict")

            fingerprint_values = {
                "stage": requested_stage,
                "source_version": current_source["version"] if material_changed else row["source_version"],
                "source_digest": current_source["digest"] if material_changed else row["source_digest"],
                "parse_result_id": current_source["parse_result_id"] if material_changed else row["parse_result_id"],
                "assessment_revision": target_assessment_revision,
                **configuration,
            }
            pinned_fingerprint = self._fingerprint(**fingerprint_values)
            now = _stamp(_now(self.clock))
            request_audit_key = f"{self.store.workspace_key}:retry-request:{sha256(idempotency_key.encode('utf-8')).hexdigest()}"
            exhausted = int(row["retry_count"]) >= int(row["max_retries"])
            mode = "same_run"
            result_job_id = job_id
            publish_row = None
            created = False
            replay_status = None
            republish_existing = False
            with db:
                db.execute("BEGIN IMMEDIATE")
                prior_request = db.execute(
                    "SELECT * FROM durable_job_retry WHERE workspace_key=? AND request_key=?",
                    (self.store.workspace_key, idempotency_key),
                ).fetchone()
                if prior_request:
                    if (prior_request["request_fingerprint"] != request_fingerprint
                            or prior_request["prior_job_id"] != job_id
                            or prior_request["stage"] != requested_stage):
                        raise JobError("The retry idempotency key is already bound to a different request.", "idempotency_conflict")
                    result = db.execute(
                        "SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?",
                        (self.store.workspace_key, prior_request["result_job_id"]),
                    ).fetchone()
                    if not result:
                        raise JobError(code="retry_conflict")
                    result_stage = db.execute(
                        "SELECT * FROM durable_job_stage WHERE job_id=? AND stage=?",
                        (result["job_id"], prior_request["stage"]),
                    ).fetchone()
                    if (result["status"] == "failed"
                            and result["failure_code"] == "queue_publication_failed"
                            and result_stage is not None
                            and result_stage["failure_code"] == "queue_publication_failed"):
                        db.execute(
                            """UPDATE durable_job
                               SET status='queued', completed_at=NULL, failure_code=NULL,
                                   outcome_code=NULL, progress=0, next_action='worker_execution'
                               WHERE workspace_key=? AND job_id=? AND status='failed'
                                 AND failure_code='queue_publication_failed'""",
                            (self.store.workspace_key, result["job_id"]),
                        )
                        db.execute(
                            """UPDATE durable_job_stage
                               SET status='queued', completed_at=NULL, failure_code=NULL,
                                   outcome_code=NULL, progress=0
                               WHERE job_id=? AND stage=? AND status='failed'
                                 AND failure_code='queue_publication_failed'""",
                            (result["job_id"], prior_request["stage"]),
                        )
                        self._audit(
                            db, self.store.workspace_key, result["job_id"], result["run_id"],
                            prior_request["stage"], "queue_republished",
                            f"{self.store.workspace_key}:republish:{sha256(idempotency_key.encode('utf-8')).hexdigest()}",
                        )
                        publish_row = db.execute(
                            "SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?",
                            (self.store.workspace_key, result["job_id"]),
                        ).fetchone()
                        result_job_id = result["job_id"]
                        created = True
                        republish_existing = True
                    else:
                        stages = db.execute(
                            "SELECT * FROM durable_job_stage WHERE job_id=? ORDER BY ordinal",
                            (result["job_id"],),
                        ).fetchall()
                        child = db.execute(
                            "SELECT job_id FROM durable_job WHERE workspace_key=? AND parent_job_id=? ORDER BY created_at, job_id LIMIT 1",
                            (self.store.workspace_key, result["job_id"]),
                        ).fetchone()
                        replay_status = _safe_status(result, stages, child["job_id"] if child else None)
                elif exhausted and not (configuration_changed or material_changed):
                    mode = "manual_review"
                    db.execute(
                        "UPDATE durable_job SET next_action='manual_review' WHERE workspace_key=? AND job_id=?",
                        (self.store.workspace_key, job_id),
                    )
                    self._audit(db, self.store.workspace_key, job_id, row["run_id"], requested_stage,
                                "retry_manual_review", request_audit_key, code="retry_exhausted")
                elif configuration_changed or material_changed:
                    mode = "new_run"
                    result_job_id = f"job_{token_hex(16)}"
                    result_run_id = f"run_{token_hex(16)}"
                    retry_idempotency = f"retry-{token_hex(16)}"
                    new_envelope = current.envelope(
                        "processing_job", entity=row["entity"] or None,
                        revision=target_assessment_revision,
                        request_id=correlation_id or current.request_id,
                    ).as_dict()
                    new_correlation = correlation_id or current.request_id or token_hex(8)
                    db.execute(
                        """INSERT INTO durable_job
                            (job_id,workspace_key,run_id,parent_job_id,idempotency_key,request_fingerprint,envelope,entity,stage,source_id,source_version,source_digest,parse_result_id,
                            assessment,assessment_revision,profile_snapshot,baseline_snapshot,parser_version,model_version,template_version,
                            configuration_version,validation_state,blocker_code,status,current_stage,progress,retry_count,max_retries,created_at,queued_at,next_action,correlation_id)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (result_job_id, self.store.workspace_key, result_run_id, job_id, retry_idempotency,
                         pinned_fingerprint, _json(new_envelope), row["entity"], requested_stage,
                         row["source_id"], current_source["version"], current_source["digest"], current_source["parse_result_id"],
                         row["assessment"], target_assessment_revision, _json(target_profile), _json(target_baseline),
                         configuration["parser_version"], configuration["model_version"],
                         configuration["template_version"], configuration["configuration_version"], "not_run", None,
                         "queued", requested_stage, 0, 0, row["max_retries"], now, now,
                         "worker_execution", new_correlation),
                    )
                    db.execute(
                        "UPDATE durable_job SET next_action='view_next_run' WHERE workspace_key=? AND job_id=?",
                        (self.store.workspace_key, job_id),
                    )
                    old_stages = db.execute(
                        "SELECT * FROM durable_job_stage WHERE job_id=? ORDER BY ordinal",
                        (job_id,),
                    ).fetchall()
                    for item in old_stages:
                        is_target = item["stage"] == requested_stage
                        new_status = "queued" if is_target else item["status"]
                        new_progress = 0 if is_target else item["progress"]
                        new_attempts = 0 if is_target else item["attempts"]
                        new_retry_count = 0 if is_target else item["retry_count"]
                        new_created = now if is_target else item["created_at"]
                        new_started = None if is_target else item["started_at"]
                        new_completed = None if is_target else item["completed_at"]
                        new_failure = None if is_target else item["failure_code"]
                        new_outcome = None if is_target else item["outcome_code"]
                        new_result = None if is_target else item["result_revision"]
                        db.execute(
                            """INSERT INTO durable_job_stage
                               (job_id,stage,run_id,ordinal,status,progress,attempts,retry_count,created_at,started_at,completed_at,
                                failure_code,outcome_code,result_revision,lease_owner,lease_expires_at,idempotency_key)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (result_job_id, item["stage"], result_run_id, item["ordinal"], new_status, new_progress,
                             new_attempts, new_retry_count, new_created, new_started, new_completed, new_failure,
                             new_outcome, new_result, None, None, f"{result_job_id}:{item['stage']}:{result_run_id}"),
                        )
                        if not is_target and item["status"] == "completed":
                            completion_audits = db.execute(
                                """SELECT id, progress, code, created_at
                                   FROM durable_job_audit
                                   WHERE workspace_key=? AND job_id=? AND stage=? AND event='stage_completed'
                                   ORDER BY created_at, id""",
                                (self.store.workspace_key, job_id, item["stage"]),
                            ).fetchall()
                            for audit in completion_audits:
                                self._audit(
                                    db, self.store.workspace_key, result_job_id, result_run_id,
                                    item["stage"], "stage_reused",
                                    f"{self.store.workspace_key}:reused:{result_job_id}:{item['stage']}:{audit['id']}",
                                    progress=audit["progress"], code=audit["code"],
                                    created_at=audit["created_at"],
                                )
                    self._audit(db, self.store.workspace_key, job_id, row["run_id"], requested_stage,
                                "retry_requested", request_audit_key, code="new_run")
                    self._audit(db, self.store.workspace_key, result_job_id, result_run_id, requested_stage,
                                "job_accepted", f"accepted:{result_job_id}:{result_run_id}")
                    publish_row = db.execute(
                        "SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?",
                        (self.store.workspace_key, result_job_id),
                    ).fetchone()
                    created = True
                else:
                    mode = "same_run"
                    next_retry = int(row["retry_count"]) + 1
                    db.execute(
                        """UPDATE durable_job
                           SET status='queued', retry_count=?, completed_at=NULL, failure_code=NULL,
                               validation_state='not_run', blocker_code=NULL,
                               outcome_code=NULL, progress=0, next_action='worker_execution',
                               lease_owner=NULL, lease_expires_at=NULL
                           WHERE workspace_key=? AND job_id=?""",
                        (next_retry, self.store.workspace_key, job_id),
                    )
                    db.execute(
                        """UPDATE durable_job_stage
                           SET status='queued', retry_count=?, completed_at=NULL, failure_code=NULL,
                               outcome_code=NULL, progress=0, lease_owner=NULL, lease_expires_at=NULL
                           WHERE job_id=? AND stage=?""",
                        (next_retry, job_id, requested_stage),
                    )
                    self._audit(db, self.store.workspace_key, job_id, row["run_id"], requested_stage,
                                "retry_requested", request_audit_key, code="same_run")
                    publish_row = db.execute(
                        "SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?",
                        (self.store.workspace_key, job_id),
                    ).fetchone()
                    created = True
                if prior_request is None:
                    db.execute(
                        """INSERT INTO durable_job_retry
                           (workspace_key,request_key,request_fingerprint,prior_job_id,result_job_id,stage,mode,created_at)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (self.store.workspace_key, idempotency_key, request_fingerprint,
                         job_id, result_job_id, requested_stage, mode, now),
                    )
                if mode == "manual_review":
                    publish_row = db.execute(
                        "SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?",
                        (self.store.workspace_key, job_id),
                    ).fetchone()
            if replay_status is not None:
                return replay_status, False
            if mode == "manual_review":
                stages = db.execute("SELECT * FROM durable_job_stage WHERE job_id=? ORDER BY ordinal", (job_id,)).fetchall()
                return _safe_status(publish_row, stages), False
        if publish_row is not None and created:
            try:
                self.publisher.publish(self._message(publish_row))
            except JobError:
                self._fail_publication(result_job_id, publish_row["run_id"], requested_stage)
                raise
            except Exception as exc:
                self._fail_publication(result_job_id, publish_row["run_id"], requested_stage)
                raise QueuePublicationError from exc
            self._telemetry("retry_republished" if republish_existing else "retry_queued",
                            result_job_id, publish_row["run_id"], requested_stage,
                            retry_count=publish_row["retry_count"], outcome=mode,
                            correlation_id=publish_row["correlation_id"])
        return self.status(result_job_id, current), created

    def claim(self, message, owner):
        if not isinstance(message, dict) or set(message) != {"job_id", "run_id", "workspace_key", "stage", "idempotency_key"}:
            raise JobError(code="invalid_message")
        if (not isinstance(owner, str) or not KEY.fullmatch(owner)
                or any(not isinstance(message[field], str) for field in message)
                or message["workspace_key"] != self.store.workspace_key
                or not JOB_ID.fullmatch(message["job_id"]) or not RUN_ID.fullmatch(message["run_id"])
                or not KEY.fullmatch(message["idempotency_key"])):
            raise JobError(code="authorization_denied")
        stage = _stage(message.get("stage"))
        now = _now(self.clock)
        expiry = _stamp(now + timedelta(seconds=self.lease_seconds))
        now_text = _stamp(now)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM durable_job WHERE job_id=? AND workspace_key=? AND run_id=? AND idempotency_key=?",
                             (message["job_id"], self.store.workspace_key, message["run_id"], message["idempotency_key"])).fetchone()
            stage_row = db.execute("SELECT * FROM durable_job_stage WHERE job_id=? AND stage=? AND run_id=?",
                                   (message["job_id"], stage, message["run_id"])).fetchone()
            if not job or not stage_row:
                raise JobError(code="authorization_denied")
            if stage_row["status"] == "completed" or job["status"] in {"completed", "failed"}:
                return {"claimed": False, "completed": job["status"] == "completed", "terminal": True, "job_id": message["job_id"], "stage": stage}
            if stage_row["status"] == "blocked" or job["status"] == "blocked":
                return {"claimed": False, "completed": False, "blocked": True, "terminal": True, "job_id": message["job_id"], "stage": stage}
            if stage_row["status"] == "running" and stage_row["lease_expires_at"] and stage_row["lease_expires_at"] > now_text:
                return {"claimed": False, "completed": False, "job_id": message["job_id"], "stage": stage}
            attempts = int(stage_row["attempts"]) + 1
            stage_update = db.execute("UPDATE durable_job_stage SET status='running', attempts=?, started_at=COALESCE(started_at,?), lease_owner=?, lease_expires_at=? WHERE job_id=? AND stage=? AND run_id=? AND (status='queued' OR (status='running' AND lease_expires_at <= ?))",
                                     (attempts, now_text, owner, expiry, message["job_id"], stage, message["run_id"], now_text))
            if stage_update.rowcount != 1:
                return {"claimed": False, "completed": False, "job_id": message["job_id"], "stage": stage}
            db.execute("UPDATE durable_job SET status='running', current_stage=?, started_at=COALESCE(started_at,?), lease_owner=?, lease_expires_at=?, next_action='worker_execution' WHERE job_id=? AND run_id=? AND status IN ('queued','running')",
                       (stage, now_text, owner, expiry, message["job_id"], message["run_id"]))
            self._audit(db, self.store.workspace_key, message["job_id"], message["run_id"], stage, "stage_claimed", f"claim:{message['job_id']}:{stage}:{attempts}")
            self._telemetry("claimed", message["job_id"], message["run_id"], stage, progress=stage_row["progress"], retry_count=stage_row["retry_count"])
            return {"claimed": True, "completed": False, "job_id": message["job_id"], "stage": stage, "attempts": attempts}

    def renew_lease(self, job_id, stage, run_id, owner, visibility_hook=None):
        """Extend a live lease and optionally extend the queue visibility timeout."""
        if not all(isinstance(value, str) for value in (job_id, stage, run_id, owner)):
            return False
        stage = _stage(stage)
        now = _now(self.clock)
        expiry = _stamp(now + timedelta(seconds=self.lease_seconds))
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            stage_update = db.execute("UPDATE durable_job_stage SET lease_expires_at=? WHERE job_id=? AND stage=? AND run_id=? AND lease_owner=? AND status='running' AND lease_expires_at > ?",
                                     (expiry, job_id, stage, run_id, owner, _stamp(now))).rowcount
            job_update = db.execute("UPDATE durable_job SET lease_expires_at=? WHERE job_id=? AND run_id=? AND lease_owner=? AND status='running'",
                                    (expiry, job_id, run_id, owner)).rowcount
        if stage_update == 1 and job_update == 1:
            if visibility_hook is not None:
                try:
                    visibility_hook(expiry)
                except Exception:
                    return False
            self._telemetry("lease_renewed", job_id, run_id, stage)
            return True
        return False

    def _provider_start(self, job_id, stage, run_id, owner):
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT workspace_key FROM durable_job WHERE job_id=? AND run_id=?", (job_id, run_id)).fetchone()
            if not row:
                return False
            inserted = self._audit(db, row["workspace_key"], job_id, run_id, stage, "provider_started", f"provider-started:{job_id}:{stage}:{run_id}")
            return inserted.rowcount == 1

    def _progress(self, job_id, stage, run_id, owner, progress):
        progress = max(0, min(99, int(progress)))
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT workspace_key,correlation_id FROM durable_job WHERE job_id=? AND run_id=? AND lease_owner=? AND status='running'", (job_id, run_id, owner)).fetchone()
            if not row:
                return False
            db.execute("UPDATE durable_job_stage SET progress=? WHERE job_id=? AND stage=? AND run_id=? AND lease_owner=? AND status='running'", (progress, job_id, stage, run_id, owner))
            db.execute("UPDATE durable_job SET progress=? WHERE job_id=? AND run_id=? AND lease_owner=? AND status='running'", (progress, job_id, run_id, owner))
            self._audit(db, row["workspace_key"], job_id, run_id, stage, "progress_updated", f"progress:{job_id}:{stage}:{run_id}:{progress}", progress=progress)
        self._telemetry("progress", job_id, run_id, stage, progress=progress, correlation_id=row["correlation_id"])
        return True

    def _reauthorize_and_validate(self, job_id, stage):
        with closing(self.store.connect()) as db:
            job = db.execute("SELECT * FROM durable_job WHERE workspace_key=? AND job_id=?", (self.store.workspace_key, job_id)).fetchone()
            if not job:
                raise JobError(code="authorization_denied")
            envelope = BackgroundAuthorizationEnvelope.from_dict(_decoded(job["envelope"], dict))
            if envelope.identity_ref.startswith("local:"):
                context = self._local_context(envelope)
            else:
                context = envelope.reauthorize(self.store, entity=job["entity"] or None, revision=job["assessment_revision"])
            source = db.execute("SELECT id, version, digest, parse_result_id, body_text, content_type FROM source WHERE workspace_key=? AND id=?", (self.store.workspace_key, job["source_id"])).fetchone()
            if (not source or source["version"] != job["source_version"]
                    or source["digest"] != job["source_digest"]
                    or source["parse_result_id"] != job["parse_result_id"]):
                raise JobError(code="stale_input")
            assessment = None
            if job["assessment"] is not None:
                assessment = db.execute("SELECT * FROM assessment_revision WHERE workspace_key=? AND assessment=? AND revision=?",
                                        (self.store.workspace_key, job["assessment"], job["assessment_revision"])).fetchone()
                if not assessment:
                    assessment = db.execute("SELECT * FROM assessment_revision WHERE workspace_key=? AND assessment=? AND idempotency_key=?",
                                            (self.store.workspace_key, job["assessment"], f"{job_id}:{stage}:{job['run_id']}" )).fetchone()
                if not assessment:
                    raise JobError(code="stale_input")
                data = _decoded(assessment["payload"], dict)
                if (data.get("source_id") != source["id"] or data.get("source_version") != source["version"]
                        or data.get("source_digest") != source["digest"] or data.get("entity") != job["entity"]):
                    raise JobError(code="stale_input")
                if _json(data.get("profile_snapshot")) != job["profile_snapshot"] or _json(data.get("baseline_snapshot")) != job["baseline_snapshot"]:
                    raise JobError(code="stale_input")
            expected = {
                "parser_version": self.env.get("RBI_PARSER_VERSION", "parser-v1"),
                "model_version": self.env.get("RBI_MODEL_NAME", "extractive"),
                "template_version": self.env.get("RBI_TEMPLATE_VERSION", TEMPLATE_VERSION),
                "configuration_version": self.env.get("RBI_PROCESS_CONFIGURATION_VERSION", "processing-v1"),
            }
            if any(job[key] != expected[key] for key in expected):
                raise JobError(code="stale_input")
        return job, source, assessment, context

    def _block(self, job_id, stage, code, run_id=None, owner=None):
        now = _stamp(_now(self.clock))
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT workspace_key,run_id FROM durable_job WHERE job_id=?", (job_id,)).fetchone()
            if not row:
                return
            guard = " AND run_id=? AND lease_owner=?" if run_id is not None and owner is not None else ""
            params = (now, code, job_id, stage, run_id, owner) if guard else (now, code, job_id, stage)
            db.execute("UPDATE durable_job_stage SET status='blocked', completed_at=?, failure_code=?, lease_owner=NULL, lease_expires_at=NULL WHERE job_id=? AND stage=? AND status != 'completed'" + guard, params)
            job_params = (now, code, job_id, run_id, owner) if guard else (now, code, job_id)
            db.execute("UPDATE durable_job SET status='blocked', completed_at=?, failure_code=?, validation_state='blocked', blocker_code=?, next_action='review_and_resubmit', lease_owner=NULL, lease_expires_at=NULL WHERE job_id=? AND status != 'completed'" + (" AND run_id=? AND lease_owner=?" if guard else ""), (now, code, code, job_id, run_id, owner) if guard else (now, code, code, job_id))
            self._audit(db, row["workspace_key"], job_id, row["run_id"], stage, "stage_blocked", f"blocked:{job_id}:{stage}:{code}", code=code)
        self._telemetry("blocked", job_id, row["run_id"], stage, outcome="blocked", code=code)

    def _fail(self, job_id, stage, code, retryable, run_id=None, owner=None):
        now = _stamp(_now(self.clock))
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM durable_job WHERE job_id=?", (job_id,)).fetchone()
            stage_row = db.execute("SELECT * FROM durable_job_stage WHERE job_id=? AND stage=?", (job_id, stage)).fetchone()
            if not row or not stage_row or stage_row["status"] == "completed":
                return True
            if run_id is not None and (row["run_id"] != run_id or stage_row["run_id"] != run_id or stage_row["lease_owner"] != owner):
                return False
            retries = int(row["retry_count"])
            exhausted = not retryable or retries >= int(row["max_retries"])
            guard = (job_id, stage, row["run_id"], owner)
            if exhausted:
                job_update = db.execute("UPDATE durable_job SET status='failed', completed_at=?, failure_code=?, next_action='manual_review', lease_owner=NULL, lease_expires_at=NULL WHERE job_id=? AND run_id=? AND lease_owner=? AND status='running'",
                                        (now, code, job_id, row["run_id"], owner))
                if job_update.rowcount != 1:
                    return False
                stage_update = db.execute("UPDATE durable_job_stage SET status='failed', completed_at=?, failure_code=?, lease_owner=NULL, lease_expires_at=NULL WHERE job_id=? AND stage=? AND run_id=? AND lease_owner=? AND status='running'",
                                          (now, code, *guard))
                if stage_update.rowcount != 1:
                    raise JobError("The processing lease is no longer owned by this worker.", "lease_lost", True)
                event, key = "job_failed", f"failed:{job_id}:{stage}:{code}:{retries}"
            else:
                retries += 1
                job_update = db.execute("UPDATE durable_job SET status='queued', retry_count=?, failure_code=?, next_action='retry_stage', lease_owner=NULL, lease_expires_at=NULL WHERE job_id=? AND run_id=? AND lease_owner=? AND status='running'",
                                        (retries, code, job_id, row["run_id"], owner))
                if job_update.rowcount != 1:
                    return False
                stage_update = db.execute("UPDATE durable_job_stage SET status='queued', retry_count=?, failure_code=?, lease_owner=NULL, lease_expires_at=NULL WHERE job_id=? AND stage=? AND run_id=? AND lease_owner=? AND status='running'",
                                          (retries, code, job_id, stage, row["run_id"], owner))
                if stage_update.rowcount != 1:
                    raise JobError("The processing lease is no longer owned by this worker.", "lease_lost", True)
                event, key = "stage_retry_queued", f"retry:{job_id}:{stage}:{retries}"
            self._audit(db, row["workspace_key"], job_id, row["run_id"], stage, event, key, code=code)
            terminal = exhausted
        self._telemetry("failed" if terminal else "retry_queued", job_id, row["run_id"], stage, retry_count=retries, outcome="failed" if terminal else "retry", code=code, correlation_id=row["correlation_id"])
        return terminal

    def _complete(self, job_id, stage, outcome, result_revision=None, run_id=None, owner=None):
        now = _stamp(_now(self.clock))
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM durable_job WHERE job_id=?", (job_id,)).fetchone()
            stage_row = db.execute("SELECT * FROM durable_job_stage WHERE job_id=? AND stage=?", (job_id, stage)).fetchone()
            if not row or not stage_row or stage_row["status"] == "completed":
                return False
            if run_id is not None and (row["run_id"] != run_id or stage_row["run_id"] != run_id or stage_row["lease_owner"] != owner):
                return False
            stage_update = db.execute("UPDATE durable_job_stage SET status='completed', progress=100, completed_at=?, outcome_code=?, result_revision=?, lease_owner=NULL, lease_expires_at=NULL WHERE job_id=? AND stage=? AND run_id=? AND lease_owner=? AND status='running'",
                                     (now, outcome, result_revision, job_id, stage, row["run_id"], owner or stage_row["lease_owner"]))
            job_update = db.execute("UPDATE durable_job SET status='completed', progress=100, completed_at=?, outcome_code=?, next_action='review_result', lease_owner=NULL, lease_expires_at=NULL WHERE job_id=? AND run_id=? AND lease_owner=? AND status='running'",
                                    (now, outcome, job_id, row["run_id"], owner or row["lease_owner"]))
            if stage_update.rowcount != 1 or job_update.rowcount != 1:
                raise JobError("The processing lease is no longer owned by this worker.", "lease_lost", True)
            self._audit(db, row["workspace_key"], job_id, row["run_id"], stage, "stage_completed", f"completed:{job_id}:{stage}:{row['run_id']}", progress=100)
        self._telemetry("completed", job_id, row["run_id"], stage, progress=100, outcome=outcome, correlation_id=row["correlation_id"])
        return True

    def execute(self, message, owner="worker"):
        claim = self.claim(message, owner)
        if not claim.get("claimed"):
            return claim
        stage = claim["stage"]
        job_id = claim["job_id"]
        run_id = message["run_id"]
        try:
            job, source, assessment, context = self._reauthorize_and_validate(job_id, stage)
            self._progress(job_id, stage, run_id, owner, 25)
            if stage in {"extraction", "ocr"}:
                if stage == "ocr" and source["content_type"] != "application/pdf":
                    raise JobError("OCR requires a PDF source.", "unsupported_content_type")
                if source["content_type"] == "application/pdf":
                    self.renew_lease(job_id, stage, run_id, owner)
                    self.store.extract_pdf(source["id"], context=context)
                    outcome = "ocr_complete" if stage == "ocr" else "extraction_complete"
                elif source["body_text"]:
                    outcome = "source_text_available"
                else:
                    raise JobError("The source has no supported extracted content.", "unsupported_content_type")
                result_revision = None
            else:
                if not assessment or not source["body_text"]:
                    raise JobError(code="stale_input")
                self._progress(job_id, stage, run_id, owner, 50)
                provider_started = self._provider_start(job_id, stage, run_id, owner)
                if not provider_started:
                    with closing(self.store.connect()) as db:
                        existing = db.execute("SELECT * FROM assessment_revision WHERE workspace_key=? AND assessment=? AND idempotency_key=?",
                                              (self.store.workspace_key, job["assessment"], f"{job_id}:{stage}:{run_id}")).fetchone()
                    if not existing:
                        raise JobError("A prior provider attempt is still resolving.", "provider_in_progress", True)
                    data = _decoded(existing["payload"], dict)
                    result_revision = existing["revision"]
                    outcome = "proposal_draft_reused"
                    completed = self._complete(job_id, stage, outcome, result_revision, run_id, owner)
                    return {"claimed": True, "completed": completed, "terminal": completed, "job_id": job_id, "stage": stage, "outcome": outcome}
                self.renew_lease(job_id, stage, run_id, owner)
                workflow = Workflow(self.store)
                data = workflow.mutate(job["assessment"], job["assessment_revision"], context.role, "generate_model", {
                                       "job_id": job["job_id"], "run_id": job["run_id"],
                                       "parser_version": job["parser_version"], "model_version": job["model_version"],
                                       "template_version": job["template_version"],
                                       "configuration_version": job["configuration_version"],
                                       "parse_result_id": job["parse_result_id"],
                                       },
                                       identity=context.identity_ref, context=context,
                                       idempotency_key=f"{job_id}:{stage}:{job['run_id']}")
                if data.get("validation_state") == "blocked":
                    code = data.get("blocker_code") or "evidence_malformed"
                    self._block(job_id, stage, code, run_id, owner)
                    return {"claimed": True, "completed": False, "blocked": True, "terminal": True,
                            "job_id": job_id, "stage": stage, "failure_code": code}
                self._progress(job_id, stage, run_id, owner, 90)
                with closing(self.store.connect()) as db:
                    result_revision = db.execute("SELECT MAX(revision) FROM assessment_revision WHERE workspace_key=? AND assessment=? AND idempotency_key=?",
                                                (self.store.workspace_key, job["assessment"], f"{job_id}:{stage}:{job['run_id']}")).fetchone()[0]
                outcome = "proposal_draft_created" if data is not None else "proposal_draft_reused"
            completed = self._complete(job_id, stage, outcome, result_revision, run_id, owner)
            return {"claimed": True, "completed": completed, "terminal": completed, "job_id": job_id, "stage": stage, "outcome": outcome}
        except AuthorizationDenied as exc:
            code = getattr(exc, "code", "authorization_denied")
            self._block(job_id, stage, code, run_id, owner)
            return {"claimed": True, "completed": False, "blocked": True, "terminal": True, "job_id": job_id, "stage": stage, "failure_code": code}
        except JobError as exc:
            if exc.code in {"stale_input", "authorization_denied", "scope_denied", "role_denied", "stale_access"}:
                self._block(job_id, stage, exc.code, run_id, owner)
                terminal = True
            else:
                terminal = self._fail(job_id, stage, exc.code, exc.retryable, run_id, owner)
            return {"claimed": True, "completed": False, "terminal": terminal, "job_id": job_id, "stage": stage, "failure_code": exc.code}
        except (IntakeError, OSError, TypeError, ValueError) as exc:
            code = getattr(exc, "code", None)
            if code in {"unsafe_evidence", "evidence_unavailable", "evidence_malformed", "unsupported_evidence",
                        "payload_too_large", "anchor_unresolved", "anchor_ambiguous", "stale_evidence"}:
                self._block(job_id, stage, code, run_id, owner)
                return {"claimed": True, "completed": False, "blocked": True, "terminal": True,
                        "job_id": job_id, "stage": stage, "failure_code": code}
            terminal = self._fail(job_id, stage, "stage_failed", True, run_id, owner)
            return {"claimed": True, "completed": False, "terminal": terminal, "job_id": job_id, "stage": stage, "failure_code": "stage_failed"}
        except Exception:
            terminal = self._fail(job_id, stage, "stage_failed", True, run_id, owner)
            return {"claimed": True, "completed": False, "terminal": terminal, "job_id": job_id, "stage": stage, "failure_code": "stage_failed"}

    def recover_expired(self, republish=False):
        now = _stamp(_now(self.clock))
        recovered = 0
        messages = []
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT s.job_id,s.stage,s.run_id,j.workspace_key,s.attempts FROM durable_job_stage AS s JOIN durable_job AS j ON j.job_id=s.job_id WHERE s.status='running' AND s.lease_expires_at IS NOT NULL AND s.lease_expires_at <= ?", (now,)).fetchall()
            for row in rows:
                db.execute("UPDATE durable_job_stage SET status='queued', lease_owner=NULL, lease_expires_at=NULL WHERE job_id=? AND stage=? AND run_id=? AND status='running' AND lease_expires_at <= ?", (row["job_id"], row["stage"], row["run_id"], now))
                db.execute("UPDATE durable_job SET status='queued', next_action='retry_stage', lease_owner=NULL, lease_expires_at=NULL WHERE job_id=? AND run_id=? AND status='running'", (row["job_id"], row["run_id"]))
                self._audit(db, row["workspace_key"], row["job_id"], row["run_id"], row["stage"], "lease_recovered", f"recovered:{row['job_id']}:{row['stage']}:{row['attempts']}")
                if republish:
                    messages.append({"job_id": row["job_id"], "run_id": row["run_id"], "workspace_key": row["workspace_key"], "stage": row["stage"], "idempotency_key": db.execute("SELECT idempotency_key FROM durable_job WHERE job_id=?", (row["job_id"],)).fetchone()[0]})
                recovered += 1
        for message in messages:
            self.publisher.publish(message)
            self._telemetry("lease_recovered", message["job_id"], message["run_id"], message["stage"])
        return recovered
