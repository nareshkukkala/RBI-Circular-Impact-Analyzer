---
title: 'Apply retention and purge policies'
type: 'feature'
created: '2026-12-01'
status: 'done'
route: 'dispatch'
baseline_commit: '51dd806'
review_loop_iteration: 1
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-2-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/platform-contract-phase2.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-2-2-store-document-artifacts-in-protected-object-storage.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Protected artifacts currently have no repeatable lifecycle evaluation. A production purge must be configurable, preserve evidence needed by active or auditable work, and leave an auditable record of both removals and deferred decisions.

**Approach:** Add a versioned retention-run/event schema and a provider-neutral purge service. Retention policies specify a default age and optional artifact-type ages. Each run evaluates workspace-scoped artifacts, records protected/deferred/purged decisions, deletes object bytes before metadata, and remains safe to retry. Assessment references, approval history, exports, and unresolved integrations create holds.

**Decisions:** Do not invent a customer retention schedule or legal-hold duration. Local tests use a mode-0700 object store; managed execution uses the existing version-aware object-store boundary and a separately authorized purge runtime. Purge never deletes relational assessment history or source rows in this slice.

</frozen-after-approval>

## Boundaries & Constraints

**Always:** Require positive bounded day counts, scope every run to one workspace, preserve active/referenced evidence, record safe identifiers/digests/reasons, delete object bytes before metadata, and make repeated runs idempotent.

**Never:** Purge approved/referenced or unresolved evidence, silently select a customer policy, delete protected history, log document content, or treat a failed object delete as a successful purge.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|----------------------------|----------------|
| EVALUATE | Workspace artifacts and validated policy | Candidates classified as eligible, protected, or deferred with reasons | Invalid policy fails before a run starts |
| REFERENCED_ARTIFACT | Artifact is pinned by an assessment revision, approval, export, or unresolved integration | Artifact remains and a protected event records the hold reason | No content is disclosed |
| EXPIRED_ARTIFACT | Artifact is older than its type-specific cutoff and unreferenced | Object bytes and metadata are removed; purge event records digest/key and result | Storage failure becomes deferred/retryable |
| REPEAT_RUN | Prior purge already removed an eligible artifact | No error, no duplicate removal, new run completes with zero additional purge | Missing object is treated idempotently only when metadata is still removable |
| DRY_RUN | Operator requests evaluation without deletion | Decisions are recorded as deferred/dry-run and no bytes or metadata change | Safe summary only |

## Code Map

- `circular_app/migrations/` -- retention run/event migration and readiness contract.
- `circular_app/retention.py` -- policy validation, hold evaluation, purge execution, safe summary, and operator CLI.
- `circular_app/artifacts.py` -- exact-scope object deletion boundary.
- `tests/` -- policy, hold, purge, retry, idempotence, migration, transfer, and telemetry-safe coverage.

## Tasks & Acceptance

**Execution:**
- [x] Add retention run/event migration and snapshot transfer coverage.
- [x] Add validated per-artifact retention policies and a workspace-scoped evaluator.
- [x] Preserve referenced/approved/exported/unresolved evidence with recorded reasons.
- [x] Add idempotent object-first purge and safe retry/deferred outcomes.
- [x] Add operator documentation and tests without claiming live customer-policy approval.

**Acceptance Criteria:**

- Given a valid policy, when a retention run evaluates a workspace, then each eligible artifact has an explicit decision and the run summary is persisted.
- Given an artifact is active, approved, exported, pinned, or involved in an unresolved integration, when purge evaluates it, then it remains and the reason is recorded.
- Given an unreferenced artifact is expired, when purge succeeds, then its object and metadata are removed and the removal is auditable without deleting protected workflow history.
- Given object storage is unavailable, when purge runs, then the artifact remains, the result is deferred/retryable, and no content is logged.
- Given the same purge is retried, when the prior eligible artifact is already gone, then the second run completes safely without duplicating removal.

## Implementation Notes

- Added schema version 3 with workspace-owned assessment revisions, retention runs, decision events, deletion intents, object versions, and retained/protected/deferred/purged counts.
- Added `RetentionPolicy` with bounded default and per-artifact days, a local and managed PostgreSQL/S3 operator path, dry-run mode, and explicit `--confirm-purge` acknowledgement.
- Purge evaluates only the current workspace, preserves current work and approved/exported/unresolved evidence, validates canonical scope/digest keys, writes a durable deletion intent before external deletion, and treats already-missing exact object versions as retry-safe.
- Legacy artifact backfill preserves the source import timestamp so retention age is not reset during migration. The application task role still lacks object-delete permission; managed purge requires a separately authorized runtime.

## Spec Change Log

- 2026-12-01: Implemented Story 2.3 and completed the independent review/fix loop.

## Review Triage Log

| Finding | Resolution |
|---|---|
| Ordinary historical drafts were held forever | Fixed: current revisions, explicit pins, approvals, exports, and unresolved integrations hold; superseded ordinary drafts do not. |
| Assessment holds lacked workspace ownership | Fixed with `assessment_revision.workspace_key`, legacy backfill, and workspace-filtered evaluation. |
| Object deletion could diverge from audit state | Fixed with committed `deletion_started` intent, follow-up `purged`/`deferred` event, and failed-run persistence. |
| S3 exact-version retries were not idempotent | Fixed: confirmed missing versions are treated as already deleted; version is audited and required for managed deletion. |
| Malformed workflow/artifact metadata could fail open | Fixed with fail-closed holds, canonical key/digest validation, and bounded policy artifact types. |
| Managed execution and accidental deletion acknowledgement were unclear | Fixed with `--database-url` PostgreSQL/S3 support, sequence repair for retention tables, and `--confirm-purge`. |
| Physical removal of legacy `source.raw`/`body_text` and assessment `source_text` | Deferred to a compatibility-removal migration after all readers/exports move to protected artifacts. |
| Customer schedule/legal holds/live purge role and daily scheduler evidence | Deferred to Data/Security/Operations owner approval and staging execution; no policy is invented by local code. |

## Verification

**Commands:**
- `python3 -m unittest tests.test_retention tests.test_migrations tests.test_artifacts`
- `python3 -m unittest discover -s tests`
- `python3 -m compileall -q circular_app deployment scripts tests`
- `python3 scripts/verify_release.py`
- `git diff --check`

**Observed:** 134 tests passed, 1 PostgreSQL integration test skipped because `RBI_TEST_POSTGRES_URL` is not configured; retention CLI smoke, migration round trip, compile/JSON/diff checks, release verification, and hash-locked dependency validation passed.
