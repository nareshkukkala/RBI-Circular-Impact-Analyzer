---
title: 'Retry failed stages without losing reviewed work'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '16cee163a5c196ba294afc74d1400a865e191d3f'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-4-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-4-1-submit-and-track-durable-processing-jobs.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 4.1 can requeue transient failures, but it does not yet provide an authorized retry/resume action that clearly preserves completed stages, reviewed edits, approvals, and prior evidence. Retry exhaustion and processing-configuration changes also need an explicit new-run/manual-review boundary.

**Approach:** Add a scope-checked retry command and status action for failed or blocked stages. Reuse the durable job's pinned inputs and completed results when safe; create a new run identity when configuration or material inputs change; preserve the old run and all reviewed content; and make duplicate retry requests idempotent.

## Boundaries & Constraints

**Always:** Retry only the failed stage or an explicitly recoverable interrupted stage. Reauthorize current workspace, entity, role, membership version, source, assessment/review revision, and pinned configuration before creating a retry. Preserve completed stage rows, artifacts, proposals, edits, approvals, and audit events as immutable history. Every retry has a bounded retry count, a distinct request idempotency key, and a safe next action. Configuration changes or exhausted retries create a new run identity or manual-review state, never a silent in-place mutation. New proposals remain non-authoritative and retain the original reviewed-content/version guards.

**Never:** Retry stale or unauthorized work; overwrite reviewed or approved content; reset retry counts by duplicate delivery; reuse a failed run after its configuration pins changed; duplicate artifacts, proposals, or audit events; include document text or credentials in retry messages/telemetry; or treat a retry request as approval or external dispatch authorization.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| RETRY_FAILED_STAGE | Authorized user requests a retry for a retryable failed stage with unchanged pins | New attempt is queued for the same failed stage; completed stages and reviewed content remain unchanged | Generic denial for wrong scope; safe conflict for non-retryable state |
| RETRY_DUPLICATE | Same retry idempotency key is submitted twice | Same retry/run response is returned; one stage attempt and audit event exist | Changed request fingerprint returns `idempotency_conflict` |
| RETRY_EXHAUSTED | Retry limit has been reached | Job remains manual review or receives a new run identity after explicit resubmission | No automatic reset or hidden retry |
| CONFIGURATION_CHANGED | Current processing configuration differs from the failed run pin | New run records the new configuration and links prior results read-only | Old run remains failed/blocked; no overwrite |
| REVIEWED_EDIT_PRESERVED | Human edit/approval exists before retry | Retry uses the pinned reviewed-content revision and cannot replace it | Revision mismatch blocks the retry with `stale_input` |
| UNAUTHORIZED_RETRY | Caller lacks current workspace/entity/role access | No new run or queue message is created | Generic denial without revealing job existence |

</frozen-after-approval>

## Code Map

- `circular_app/jobs.py` -- `DurableJobService` claim/fail/complete/audit state machine; add authorized retry/new-run commands, retry fingerprints, and preserved-run links without weakening lease or idempotency guards.
- `circular_app/worker.py` -- queue behavior and terminal/non-terminal handling; keep retries identifier-only and bounded by provider redelivery/DLQ policy.
- `circular_app/__main__.py` -- authenticated WSGI request routing; add retry/resubmit action with CSRF and generic denial semantics matching `/jobs`.
- `circular_app/workflow.py` -- expected revision, proposal, and reviewed-content guards; reuse them so retries never mutate human edits or approvals.
- `circular_app/authorization.py` -- current membership/entity/role reauthorization for retry requests and new run creation.
- `circular_app/migrations/__init__.py` -- extend durable-job schema only through a new migration for retry request/run lineage if needed; preserve existing migration history.
- `circular_app/migrations/transfer.py` and `circular_app/backup.py` -- preserve retry lineage, prior runs, and audit history through transfer/restore with workspace integrity.
- `circular_app/telemetry.py`, `deployment/staging/RUNBOOK.md`, and tests -- expose safe retry/manual-review outcomes and operator recovery steps without payloads.

## Tasks & Acceptance

**Execution:**
- [x] Add an authorized retry/resubmit service command with request fingerprint, current-scope reauthorization, retry-limit enforcement, and run lineage.
- [x] Add `/jobs/{job_id}/retry` or equivalent protected route with safe status/action responses and idempotency behavior.
- [x] Preserve completed stages, reviewed revisions, approvals, artifacts, and audit history while retrying only the failed stage.
- [x] Handle retry exhaustion and configuration changes as manual review or explicit new-run states with prior run linkage.
- [x] Extend backup/transfer, telemetry, runbooks, and focused tests for the matrix above.

**Acceptance Criteria:**
- Given a retryable failed stage and current authorization, when the user retries it, then only that stage is requeued and completed stages, reviewed edits, approvals, and anchors remain unchanged.
- Given duplicate retry requests, when the same idempotency key is submitted, then one retry run and one audit event exist; a changed request is rejected safely.
- Given retry limits are reached or configuration changes, when retry begins, then the system enters manual review or creates a new run identity linked to prior results without overwriting them.
- Given a human edit or approval changes the pinned reviewed-content revision, when a retry executes, then it is blocked as stale and cannot replace the human content.
- Given a caller loses workspace/entity/role access, when retry is requested, then no queue message or new run is created and the response is a generic denial.

## Implementation Notes

- Added schema migration 8 with a workspace-scoped retry request ledger and `parent_job_id` lineage for explicit new runs; prior migration history remains unchanged.
- Added authorized `DurableJobService.retry` handling for same-run failed-stage retries, recoverable expired leases, retry exhaustion/manual review, changed configuration/material pins, request fingerprints, generic authorization denials, and identifier-only queue publication.
- Added the protected CSRF route `/jobs/{job_id}/retry`, safe lineage in job status, retry telemetry route normalization, and staging recovery instructions.
- Extended transfer/restore validation and backup manifest ownership coverage for retry requests and linked prior runs; added focused service, route, stale-review, scope, exhaustion, and lineage tests.

## Review Triage Log

- Patched (high): retry-ledger lookup and insert are transactional; exact repeats return the original result, fingerprint/stage mismatches return `idempotency_conflict`, and publication-failed retries republish safely.
- Patched (medium): workspace-scoped retry audit keys prevent identical request keys in separate workspaces from suppressing audit events.
- Patched (high): current runtime configuration and reviewed-content revisions are revalidated; changed reviewed revisions block as stale while permitted source/configuration changes create a linked new run.
- Patched (medium): inherited completed stages retain historical timing and completion audit lineage; old runs expose the linked child run and next action.
- Patched (high): transfer validation requires existing parent jobs and consistent manual-review/new-run stage and result relationships.
- Patched (medium): migration upgrade coverage verifies durable jobs survive the retry-schema migration, including the retry ledger.
- Patched (medium): backup/restore coverage verifies retry lineage, failed prior runs, and retry ledger rows survive recovery.
- Patched (medium): expired-lease service retries are covered and republish exactly once.
- Patched (medium): HTTP retry authorization denial is covered with generic 404 behavior and no queue/ledger mutation.
- Deferred by design: live PostgreSQL, AWS SQS/DLQ replay, and provider execution remain operator-run evidence; offline tests do not claim those integrations.

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass, including retry, run-lineage, authorization, workflow, transfer, backup, telemetry, and deployment coverage.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- expected: valid manifest.
- `git diff --check` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: release verification succeeds.

**Manual checks (if no CLI):**
- Confirm the runbook explains failed-stage retry, exhaustion/manual review, configuration-change resubmission, and preservation checks without claiming live provider evidence.
