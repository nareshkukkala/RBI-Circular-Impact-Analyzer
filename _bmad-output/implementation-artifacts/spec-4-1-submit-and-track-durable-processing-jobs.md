---
title: 'Submit and track durable processing jobs'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '12ce02dca6c1da493a53196fcc03689fb2e6a26c'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-4-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-3-4-manage-secrets-and-credential-rotation.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Parsing, PDF extraction, and model proposal generation currently run synchronously inside web requests or workflow mutations. Long-running work can block the application, loses durable progress across worker restarts, and has no safe, authorized status view.

**Approach:** Add a transactional durable job and stage model backed by the existing database and staging queue/worker boundary. Submitters pin workspace, authorization, source and assessment inputs, and configuration versions; workers reauthorize before each stage, preserve completed stages, and publish only bounded progress and safe outcomes.

## Boundaries & Constraints

**Always:** Keep job records workspace-scoped and append-safe; pin source/version/digest, assessment/review revision, profile/baseline snapshots, stage, run identity, and configuration versions at submission. Reauthorize workspace, entity, role, membership version, source, and pinned revision before execution and before serving results. Queue messages contain identifiers and references only, never document text, prompts, credentials, or raw payloads. Completed stages, human edits, approvals, artifacts, and audit history remain intact across restarts. State transitions and audit events commit transactionally. Status responses expose only safe identifiers, bounded progress, timestamps, failure codes, and next actions.

**Never:** Treat a background envelope as a grant; execute stale or unauthorized work; fall back to newer source content or local/test credentials; overwrite reviewed content; duplicate results or audit events on redelivery; claim provider-side execution evidence from offline tests; or make processing output authoritative without explicit review.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| JOB_ACCEPTED | Authorized request with valid pinned inputs and supported stage | Durable job and initial stage are committed before queue publication; response returns opaque job/run identifiers | Invalid scope, revision, configuration, or queue publication fails safely without a partial job |
| JOB_STATUS | Authorized user requests a job in queued/running/completed/failed state | Status includes stage, bounded progress, safe outcome, timestamps, retry count, and next action | Cross-workspace, missing, or revoked access returns generic denial |
| WORKER_RESTART | Claimed job has completed stages and an interrupted current stage | Lease expires/recovery resumes the incomplete stage without replacing completed results | Stale or unauthorized job becomes blocked with a safe code |
| PIN_MISMATCH | Source, assessment, profile, baseline, or configuration no longer matches the job pin | Worker does not process or overwrite results | Record `stale_input`/`authorization_denied`; retain prior work and audit evidence |
| DUPLICATE_DELIVERY | Same job/stage/run message is delivered more than once | Idempotent claim and stage result; no duplicate artifact, proposal, or audit event | Safe conflict outcome; queue retry remains bounded |

</frozen-after-approval>

## Code Map

- `circular_app/migrations/__init__.py` -- schema registry/versioning; add the durable jobs, stages, and safe indexes without changing existing migration history.
- `circular_app/database.py` -- transaction and SQLite/PostgreSQL compatibility boundary; reuse it for atomic job submission, claims, and transitions.
- `circular_app/authorization.py` -- `AuthorizationContext` and background-envelope reauthorization; preserve current fail-closed checks and make job execution revalidate all pinned scope.
- `circular_app/sources.py`, `circular_app/workflow.py`, `circular_app/pdf.py`, and `circular_app/model_provider.py` -- existing synchronous extraction/proposal commands; route them through stage handlers without changing provenance or review guards.
- `circular_app/artifacts.py` -- canonical immutable artifact scope and digest enforcement; job outputs must use these boundaries.
- `circular_app/__main__.py` and `circular_app/wsgi.py` -- request routes and app construction; add authorized submit/status operations while preserving existing response and identity behavior.
- `circular_app/telemetry.py` -- safe structured fields; extend the allowlist for bounded job/stage/progress/retry/duration data only.
- `circular_app/backup.py` and `circular_app/migrations/transfer.py` -- fixed table/snapshot coverage; include durable job state without exposing payloads.
- `deployment/staging/template.json`, `circular_app/staging_entrypoint.py`, and deployment runbooks -- existing encrypted queue/DLQ and worker boundary; supply a concrete worker command and least-privilege queue permissions.

## Tasks & Acceptance

**Execution:**
- [x] Add migration and repository/service APIs for jobs, stages, leases, pins, progress, outcomes, and idempotency keys.
- [x] Add authorized submission/status routes and stage handlers for extraction/OCR/model proposal work.
- [x] Add worker entrypoint/consumer with claim, lease, reauthorization, restart recovery, bounded retries, and safe failure transitions.
- [x] Include jobs in backup/restore and workspace transfer while preserving isolation and integrity.
- [x] Extend safe telemetry, staging worker configuration, runbooks, and tests for the matrix above.

**Acceptance Criteria:**
- Given an authorized request with valid pinned inputs, when a processing stage is submitted, then a durable workspace-scoped job and stage are committed before publication and the web request returns without doing long-running work.
- Given a job is queued, running, completed, or failed, when an authorized user views it, then the response shows current stage, bounded progress, safe outcome, timestamps, retry count, and next action without document content or credentials.
- Given a worker restarts or a job's access/pins become stale, when recovery or execution occurs, then completed stages remain intact and the stale/unauthorized stage is blocked without fallback.
- Given duplicate delivery or a repeated status transition, when it is processed, then the stage result and audit event remain idempotent and no duplicate proposal or artifact is created.
- Given a backup or workspace transfer is created, when it is restored/imported, then durable job state and safe stage history are preserved with workspace isolation and integrity checks.

## Implementation Notes

- Added schema migration 6 with workspace-owned durable jobs, stages, leases, pinned inputs/configuration versions, append-safe audit events, and assessment idempotency keys.
- Added `circular_app.jobs` and `circular_app.worker` for transactional submission, identifier-only queue publication, claim/recovery, authorization and pin revalidation, bounded retry, and idempotent extraction/model stages.
- Added authorized JSON submission/status routes at `/jobs` and `/jobs/{job_id}`; status excludes document content, prompts, credentials, and raw payloads.
- Extended backup/restore and workspace transfer coverage, safe telemetry allowlisting, staging worker configuration, runbooks, and matrix tests.

## Review Triage Log

- Patched (high): retryable failures and expired leases now republish identifier-only messages or retain non-terminal delivery; tests cover retry and recovery publication.
- Patched (high): claim, renew, block, fail, and complete transitions now require the current run/lease owner and terminal states cannot be reclaimed; stale-worker coverage was added.
- Patched (high): OCR rejects unsupported content instead of reporting an unprocessed stage as complete; stage progress and lifecycle telemetry are emitted with bounded fields.
- Patched (medium): model-proposal submission is restricted to supported roles and local/test queue use is explicit; managed environments fail closed without a configured queue.
- Patched (high): local authorization is revalidated against current workspace context, and idempotency fingerprints bind reuse to the original request scope before returning prior data.
- Patched (medium): malformed queue identifiers and non-object assessment payloads receive safe job errors; PostgreSQL datetime values are normalized for JSON status responses.
- Patched (high): duplicate model execution is guarded by the pinned run/idempotency transition, and queue-publication failures can be safely republished with the same request fingerprint.
- Patched (medium): transfer validation now checks durable-job pins, state, keys, and limits; PostgreSQL audit identity sequence handling includes durable job audit rows.
- Patched (medium): WSGI `/jobs` submission/status, CSRF, duplicate, denial, queue failure, fake SQS terminal/retry behavior, and backup/transfer audit preservation now have focused coverage.
- Patched (medium): lifecycle telemetry is emitted for accepted, claimed, progress, renewal, retry, completion, blocking, failure, and recovery events without content or credentials.

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass, including durable job, worker, authorization, transfer, backup, telemetry, and deployment coverage.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- expected: valid manifest.
- `git diff --check` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: release verification succeeds.

**Manual checks (if no CLI):**
- Confirm the runbook documents worker restart, stale authorization, queue redelivery, and safe status verification without claiming live provider execution.
