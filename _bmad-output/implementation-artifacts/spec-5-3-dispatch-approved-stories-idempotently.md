---
title: 'Dispatch approved stories idempotently'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: 'df98525'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-5-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-5-2-preview-and-validate-the-jira-field-mapping.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Jira dispatch currently records an attempt inside assessment history but has no durable creation intent bound to the approved mapping, validated target, access, and exact story revision. A repeated request or a revocation between authorization and the provider call can therefore use stale inputs or risk duplicate creation.

**Approach:** Add a workspace-scoped, immutable creation-intent and outcome flow that claims one approved story at a time, revalidates every pinned input immediately before the external write, and preserves independent per-story outcomes. Require a current usable Story 5.2 snapshot ID, return per-story batch results immediately, and hold successful/uncertain rows from automatic retry until Story 5.4 reconciliation.

**Approved decisions:** Dispatch requires a current usable Story 5.2 snapshot ID; batch requests return per-story results immediately; and uncertain outcomes remain held for Story 5.4 without automatic retry.

## Boundaries & Constraints

**Always:** Require current workspace-wide Product authorization, current Compliance and Product approvals, a current enabled/valid Jira target, a current usable Story 5.2 preview/mapping snapshot, and the exact assessment/story revision. Persist the intent and all pins before `/rest/api/3/issue`; claim atomically; recheck target, mapping, approval, story, and access at claim time; keep credentials, provider responses, and document excerpts out of intent/audit/telemetry; and retain each story's status, marker, issue key, safe URL, failure code, and request identity independently.

**Never:** Create an issue without a durable claimed intent; retry a successful or uncertain outcome automatically; treat an empty Jira search as proof that retry is safe; dispatch a stale, partial, unapproved, cross-workspace, or revoked handoff; overwrite immutable intent/outcome history; or make a batch failure erase successful story references.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| ELIGIBLE_STORY | Current usable preview, approvals, target, mapping, access | One claimed intent is persisted before the Jira create call; outcome and reference are recorded | Safe failure leaves the intent retryable only when the provider result is definitely failed |
| REVOCATION_BEFORE_CLAIM | Approval, mapping, target, story, or membership changes after authorization | No external Jira request; intent is blocked/stale with pins preserved | Return a safe stale/review-required code |
| PARTIAL_BATCH | Multiple stories with mixed provider results | Successful rows remain successful; definite failures are independently retryable | Uncertain rows are held for Story 5.4 and never automatically retried |
| DUPLICATE_REQUEST | Same story, target, mapping, and request/idempotency key repeated | Existing intent/outcome is reused; no second issue is created | Conflicting request fingerprints are rejected |

</frozen-after-approval>

## Code Map

- `circular_app/delivery.py` -- reuse `JiraClient.create`, `lookup`, `JiraOutcome`, stable markers, and Story 5.2 mapping/preview pins; add creation-intent commands without changing provider response semantics.
- `circular_app/workflow.py` -- replace the current assessment-only dispatch authorization path with owner commands that bind exact approvals, story revisions, and current access before claim; preserve existing history and active-story rules.
- `circular_app/migrations/__init__.py`, `migrations/transfer.py`, and `backup.py` -- add immutable workspace-owned intent, attempt, and safe audit/outcome storage with unique idempotency/fingerprint constraints.
- `circular_app/__main__.py`, `workspace.py`, and `telemetry.py` -- require the approved preview reference, expose per-story outcomes, and emit only bounded dispatch identifiers, revisions, counts, and safe codes.
- `tests/test_workflow.py`, `tests/test_jira_integration.py`, `tests/test_jira_mapping.py`, and new dispatch tests -- cover claim races, revocation, duplicate requests, partial success, uncertain outcomes, transfer/backup, authorization, and no-write guarantees.

## Tasks & Acceptance

**Execution:**
- [x] `circular_app/delivery.py` -- add durable intent/claim/outcome service boundaries around existing Jira create and lookup calls -- prevent duplicate external writes.
- [x] `circular_app/migrations/__init__.py`, `migrations/transfer.py`, and `backup.py` -- persist immutable intent and per-story attempt evidence -- preserve workspace isolation and recovery.
- [x] `circular_app/workflow.py` -- bind dispatch to current usable preview, approvals, target, story, mapping, and access pins -- reject stale claims.
- [x] `circular_app/__main__.py`, `workspace.py`, and `telemetry.py` -- wire single/batch dispatch and bounded per-story outcomes -- keep UI and telemetry safe.
- [x] Tests -- cover the matrix, concurrency/idempotency, revocation-before-claim, partial success, uncertain hold, transfer, and authorization -- protect the external-write boundary.

**Acceptance Criteria:**
- Given a current usable preview and eligible approved story, when dispatch is authorized, then an immutable intent containing workspace, target, mapping, assessment, story, approval, access, marker, and request pins is committed before the Jira issue request.
- Given any pinned approval, mapping, target, story, or access change before claim, when dispatch runs, then it is rejected without an external Jira write and the prior intent remains auditable.
- Given repeated dispatch or a partial batch result, when the request is repeated, then successful issue references are reused, definite failures remain independently retryable, and uncertain outcomes are held without automatic retry.
- Given a duplicate idempotency key with a different request fingerprint, when dispatch is requested, then it is rejected without a provider call or duplicate audit event.

## Implementation Notes

- Snapshot-bound dispatch is now the only create/batch workflow path; legacy preview and reconciliation remain read/reconcile compatibility paths.
- Durable intent identity includes workspace, target, assessment, and story, with immutable attempt/outcome/audit rows and a single in-flight claim per intent.
- Provider writes use the exact approved preview payload and validate a supplied client against the pinned target before claim; safe transfer and backup validators protect the new records.
- Approval pins use the stored approval revision values; the assessment revision and story digest protect the rest of the approved handoff.

## Spec Change Log

## Review Triage Log

- `high / patch` — Blind and edge reviewers found that missing `snapshot_id` selected the legacy create/batch path. Verified in `workflow.py`; create/batch now reject missing snapshots and route coverage asserts no provider write.
- `medium / patch` — Verification reviewer found no snapshot-bound HTTP/workflow test. Fixed with route coverage for preview, required-snapshot rejection, durable intent, and outcome.
- `medium / patch` — Blind and edge reviewers found the v11 preview-table backfill iterated the v12 migration. Verified for partial v11 schemas; it now replays the v11 integration migration and has an upgrade test.
- `high / patch` — Blind review found intent identity omitted assessment ID. Verified identical story IDs could collide across assessments; the schema and deterministic intent ID now include assessment.
- `medium / defer` — Blind review found a crash after claim leaves an outcome-less in-flight attempt. This is intentionally held for Story 5.4 reconciliation; deferred work records the required operator path.
- `high / patch` — Blind review found the client fallback rebuilt a story instead of writing the approved payload. Verified from the dispatch branch; snapshot-bound dispatch now requires `create_payload` and sends the exact pinned payload.
- `medium / patch` — Blind review found malformed approval revisions could raise after claim. Verified against legacy approval shapes; approval pins are validated and stored before claim.
- `medium / defer` — Blind review found new durable outcomes are not yet projected into legacy assessment `jira` history/reconciliation. Story 5.4 owns that projection and reconciliation surface; deferred work records it.
- `medium / patch` — Blind review found transfer audit validation omitted intent/attempt/story/event relationships. Verified by inspection; relationship and code/status checks are now enforced.
- `medium / patch` — Blind and verification reviews found concurrency coverage was sequential only. Added a blocking two-thread claim test proving one provider call.
- `medium / patch` — Blind and verification reviews found backup/restore coverage lacked dispatch rows. Added non-empty intent/attempt/outcome/audit backup restoration assertions.
- `medium / patch` — Blind and verification reviews found live PostgreSQL dispatch coverage absent. Extended the optional integration contract with transfer and immutable-trigger checks; the local run still skips it when no PostgreSQL URL is configured.
- `medium / patch` — Edge review found a nested SQLite `BEGIN IMMEDIATE` when `Workflow.jira` called the dispatch service inside its transaction. Dispatch now happens before opening the legacy transaction.
- `medium / patch` — Edge review found an injected Jira client could target a different validated tenant. Dispatch now checks the supplied client's base URL, project, and issue type against the pinned target before claim.
- `medium / patch` — Edge review found corrupt mapping evidence could leave a claimed attempt without an outcome. Decode/configuration errors now record a definite safe failure.
- `medium / patch` — Edge review found a later batch-story exception could hide earlier independent results. Batch dispatch now returns a safe per-story failure row for later dispatch errors after initial eligibility validation.
- `carried / high / patch` — Edge review repeated the missing-snapshot bypass; the patch and route/workflow tests above cover the same verified defect.
- `carried / medium / patch` — Edge review repeated the v11 backfill gap; the integration-migration replay and upgrade test above cover the same verified defect.
- `carried / medium / patch` — Edge review repeated the nested transaction risk; the workflow dispatch relocation above covers the same verified defect.
- `carried / high / patch` — Edge review repeated the snapshot-bypass finding; the strict workflow guards above cover the same verified defect.
- `carried / medium / patch` — Edge review repeated the client-target mismatch; the pre-claim target check above covers the same verified defect.
- `carried / medium / patch` — Edge review repeated the corrupt-mapping stuck-attempt path; the safe failure recording above covers the same verified defect.
- `carried / medium / patch` — Edge review repeated the batch exception leakage; the per-story failure row above covers the same verified defect.

## Design Notes

The database transaction ends after an intent is claimed; the provider call occurs outside it. A second transaction records the typed outcome. This mirrors the existing uncertain-outcome contract while moving authorization and idempotency into durable, independently queryable records.

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass, including dispatch, mapping, workflow, migration, isolation, and route coverage.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- expected: valid manifest.
- `git diff --check` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: release verification succeeds.

**Manual checks (if no CLI):**
- Confirm duplicate requests, stale claims, and uncertain outcomes never issue a second Jira create request and that logs/audit rows contain no credentials or story text.
