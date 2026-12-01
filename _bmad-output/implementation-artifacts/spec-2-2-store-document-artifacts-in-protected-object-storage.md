---
title: 'Store document artifacts in protected object storage'
type: 'feature'
created: '2026-12-01'
status: 'done'
route: 'dispatch'
baseline_commit: 'c6d7ca9'
review_loop_iteration: 1
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-2-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/platform-contract-phase2.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-2-1-migrate-transactional-workspace-data-safely.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Original documents and derived evidence are still coupled to the relational `source.raw` field and the application host. That is unsuitable for encrypted, versioned, workspace-scoped production storage.

**Approach:** Add immutable artifact metadata to the transactional schema and a protected object-store boundary. Use private, versioned, encrypted S3-compatible storage for the managed path and a mode-0700 local object store for development/tests. Object keys and metadata carry workspace ownership, pinned source/assessment scope, content hash, media type, and provenance. Reads require an exact metadata scope match and disclose no content on denied or unavailable access.

**Decisions:** Keep the current SQLite/PostgreSQL relational boundary. Add artifact metadata through an immutable migration. Use the staging bucket contract (`RBI_ARTIFACT_BUCKET`, customer-managed encryption configuration) without claiming live AWS evidence. Preserve local deterministic fixtures through an injected object-store interface.

</frozen-after-approval>

## Boundaries & Constraints

**Always:** Preserve immutable bytes, digest, media type, workspace key, source/assessment/revision pins, provenance, object version, and safe error states. Keep raw document content out of telemetry. Reject path traversal, cross-workspace keys, overwrite of different bytes, and unauthorized scope reads.

**Never:** Make the object store public, silently fall back to a newer artifact or another workspace, overwrite an immutable version, log document bytes, or claim live AWS encryption/versioning evidence from local tests.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|----------------------------|----------------|
| PUT_ARTIFACT | Valid bytes and exact workspace/revision scope | Immutable object and metadata row with digest, media type, provenance, and object version | Storage failure is retryable and content is not logged |
| READ_ARTIFACT | Authorized exact workspace/entity/revision scope | Original bytes and validated metadata | Wrong scope returns denied without revealing existence; unavailable storage returns safe unavailable |
| DUPLICATE_PUT | Same key and same digest | Idempotent success | Same key with different digest is rejected |
| INVALID_KEY | Traversal, absolute path, or another workspace prefix | No object operation | Safe validation error |
| SCOPE_MISMATCH | Artifact pinned to another workspace/entity/revision | No content disclosure | Safe denied outcome |

## Code Map

- `circular_app/migrations/` -- versioned artifact metadata table and readiness contract.
- `circular_app/artifacts.py` -- local protected store, S3-compatible adapter boundary, scope validation, immutable writes, and safe reads.
- `circular_app/sources.py`, `circular_app/wsgi.py`, `circular_app/config.py` -- source persistence and runtime object-store wiring.
- `deployment/staging/template.json`, `deployment/staging/RUNBOOK.md` -- private bucket, encryption, versioning, and runtime contract.
- `tests/` -- metadata, scope, immutability, local storage, S3 adapter, and safe failure coverage.

## Tasks & Acceptance

**Execution:**
- [x] Add immutable artifact metadata migration and transfer/readiness coverage.
- [x] Add protected local and S3-compatible object-store adapters with exact scope checks.
- [x] Persist source originals through the artifact boundary while preserving local compatibility.
- [x] Wire managed bucket configuration and document encryption/versioning/access prerequisites.
- [x] Add tests for authorization, immutability, path safety, unavailable storage, and telemetry safety.

**Acceptance Criteria:**

- Given a source or derived artifact is persisted, when storage completes, then it has workspace ownership, immutable version metadata, hash, media type, and provenance.
- Given an artifact is requested, when access is evaluated, then workspace, entity, and pinned-revision authorization is required.
- Given storage is unavailable or access is unauthorized, when a request runs, then content is not disclosed and the item enters an explicit unavailable, denied, or retryable state without logging document text.

## Implementation Notes

- Added schema version 2 artifact metadata with immutable, workspace/source/assessment/revision/entity-pinned keys and transactional snapshot transfer.
- Local objects are mode 0700/0600, crash-safe installed, immutable, and read only through exact scope prefixes; managed objects require versioned S3-compatible storage with customer-managed KMS encryption.
- Existing source rows are backfilled before the store is considered ready. HTTP original/preview reads fail closed when protected metadata or bytes are unavailable; relational `raw` remains a compatibility column for migration and parser support.
- S3 writes require a returned object version and reconcile concurrent idempotent puts by digest. Snapshot imports validate canonical keys, provenance, size, and SHA-256 before writing objects and store the target object version.

## Spec Change Log

- 2026-12-01: Implemented Story 2.2 and completed the review/fix loop.

## Review Triage Log

| Finding | Resolution |
|---|---|
| Legacy rows lacked protected metadata | Fixed with startup backfill for original and parsed artifacts. |
| HTTP could fall back to relational raw bytes | Fixed; missing/unavailable protected artifacts return 503. |
| Scope and revision pins were not exercised end-to-end | Fixed with exact scope validation, pinned object reads, and S3 version tests. |
| S3 version was not used on reads / writes could lack a version | Fixed by requiring VersionId and passing it to get requests. |
| Task role could delete artifacts | Fixed; delete permission removed from the ECS task role. |
| Transfer import trusted artifact metadata | Fixed with canonical-key, provenance, digest, and size validation before object writes. |
| Physical removal of legacy `raw`/`body_text` columns | Deferred to a later compatibility-removal migration after all readers and exports no longer need those columns. |
| Live AWS bucket/CMK evidence | Deferred to staging deployment execution; local contract tests do not claim live cloud evidence. |

## Verification

**Commands:**
- `python3 -m unittest tests.test_artifacts tests.test_migrations tests.test_intake tests.test_runtime`
- `python3 -m unittest discover -s tests`
- `python3 -m compileall -q circular_app deployment scripts tests`
- `python3 scripts/verify_release.py`
- `git diff --check`

**Observed:** 130 tests passed, 1 PostgreSQL integration test skipped because `RBI_TEST_POSTGRES_URL` is not configured; release verification and hash-locked dependency validation passed.
