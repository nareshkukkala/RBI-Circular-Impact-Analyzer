---
title: 'Back up and restore a workspace'
type: 'feature'
created: '2026-12-01'
status: 'done'
route: 'dispatch'
baseline_commit: '4b55a75'
review_loop_iteration: 1
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-2-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/platform-contract-phase2.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-2-1-migrate-transactional-workspace-data-safely.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-2-2-store-document-artifacts-in-protected-object-storage.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The workspace transfer snapshot contains transactional rows and artifact bytes, but it does not yet provide a verifiable backup manifest or a measured restore drill proving ownership, hashes, pinned revisions, approvals, exports, and audit history survive recovery.

**Approach:** Package the existing mode-0600 snapshot into a mode-0700 backup directory with a content-free integrity manifest. Restore into a fresh migrated workspace, rehydrate protected objects, verify the manifest against restored relational and object state, and record a recovery-drill row containing safe RPO/RTO and operator-action metadata.

**Decisions:** Local/CI backup and restore are provider-neutral evidence. Managed PostgreSQL snapshots, object-store backup policies, KMS backup policy, and live staging recovery remain owner-approved provider evidence; this story must not claim them from local tests.

</frozen-after-approval>

## Boundaries & Constraints

**Always:** Keep backup files mode 0600 inside a mode-0700 directory, reject symlink/ambiguous paths, verify SHA-256 and schema/workspace identity before restore, preserve object metadata and bytes, and fail without enabling a partially verified target.

**Never:** Log document content, overwrite an existing backup or target, restore across a workspace identity mismatch, silently accept missing objects, or call local tests live AWS recovery evidence.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|----------------------------|----------------|
| CREATE_BACKUP | Ready SQLite workspace and separate absolute destination | Snapshot plus integrity manifest with counts, ownership, artifact digests, source versions, and workflow evidence summaries | Unsafe permissions, schema mismatch, or object loss fails closed |
| RESTORE | Valid backup bundle and fresh target path | Target schema/data/object bytes restored and manifest verified | Identity/hash/count mismatch leaves target unapproved and reports a safe error |
| PINNED_HISTORY | Assessment revisions with source pins, approvals, exports, and integration attempts | Restored revisions retain exact source/version/digest and safe workflow summaries | Missing/mutated evidence fails verification |
| REPEAT_RESTORE | Existing non-empty target or backup destination | No overwrite or destructive replacement | Explicit operator cleanup is required outside this command |
| RECOVERY_DRILL | Successful or failed restore with operator action | RPO/RTO, integrity result, status, and safe operator action recorded | Content and credentials are never recorded |

## Code Map

- `circular_app/backup.py` -- portable backup bundle, manifest generation, restore verification, recovery-drill recording, and operator CLI.
- `circular_app/migrations/` -- recovery-drill migration and transfer/readiness contract.
- `circular_app/migrations/transfer.py` -- relational rows and protected object bytes used by the bundle.
- `tests/` -- backup integrity, restore fidelity, path safety, mismatch, and drill evidence.
- `deployment/migrations/RUNBOOK.md`, `README.md` -- operator workflow and provider-evidence boundary.

## Tasks & Acceptance

**Execution:**
- [x] Add recovery-drill migration and transfer coverage.
- [x] Create a safe backup bundle and content-free integrity manifest.
- [x] Restore into a fresh workspace and verify ownership, hashes, source versions, pins, approvals, exports, and audit history.
- [x] Record measured RPO/RTO and operator action for successful/failed drills.
- [x] Document local evidence versus managed provider backup/restore evidence.

**Acceptance Criteria:**

- Given a ready workspace, when a backup is created, then relational rows, protected object bytes/metadata, audit rows, and an integrity manifest are present and permission-safe.
- Given a valid backup, when it is restored to a fresh target, then workspace ownership, artifact hashes, source versions, pinned revisions, approvals, exports, and retention/audit history verify before the result is marked successful.
- Given a modified manifest, missing object, identity mismatch, or non-empty target, when restore runs, then it fails closed without overwriting data and records no false success.
- Given a completed restore drill, when evidence is recorded, then RPO, RTO, integrity status, and operator action are persisted without sensitive content.

## Implementation Notes

- Schema version 4 adds `recovery_drill`; legacy schema-v3 snapshots remain importable and are normalized without inventing drill evidence.
- Backup bundles use a mode-0700 directory, mode-0600 files, external HMAC authentication, canonical relational/object hashes, source digest checks, and atomic staging promotion.
- Restore uses a fresh quarantine workspace, verifies the complete manifest before promotion, and promotes the database and artifact directory only after successful verification.
- Local/CI evidence covers SQLite and the local protected artifact store. Managed PostgreSQL snapshots, object-store versioning/replication, KMS-backed encryption, and live staging recovery remain provider-owned follow-up evidence.
- The portable JSON snapshot is not itself encrypted; operators must place it on encrypted storage and retain the HMAC key separately. Provider-native backup/KMS integration is intentionally deferred to the managed deployment work.

## Spec Change Log

- 2026-12-01: Implemented schema v4 recovery-drill evidence, authenticated portable backup bundles, quarantine restore verification, and operator runbook coverage.

## Review Triage Log

| Finding | Disposition |
|---------|-------------|
| Bundle authenticity, source/object tampering, workspace ownership, pinned source history, and audit-history completeness | Fixed with external HMAC, canonical table hashes, byte/digest validation, ownership checks, and exact metadata verification. |
| Partial backup left at the requested destination after failure | Fixed with private staging-directory creation and atomic promotion. |
| Restore target/object orphan risk | Fixed with quarantine restore and rollback of artifact promotion if database promotion fails. |
| Provider-native PostgreSQL/S3 backup, KMS encryption, and live recovery evidence | Deferred to managed deployment/operations; explicitly documented and not claimed by local verification. |
| Failure before a target workspace exists cannot persist a drill row in that target | Deferred to the operator/platform audit channel; restore never reports false success and records failed drills once a quarantine workspace exists. |

## Verification

**Commands:**
- `python3 -m unittest tests.test_backup tests.test_migrations`
- `python3 -m unittest discover -s tests`
- `python3 -m compileall -q circular_app deployment scripts tests`
- `python3 -m json.tool deployment/staging/template.json >/dev/null`
- `python3 scripts/verify_release.py`
- `git diff --check`
- `python3 -m pip install --dry-run --require-hashes -r requirements-prod.lock`
- CLI migration, backup, restore, and post-restore migration validation smoke test

**Observed:** 136 tests passed, 1 PostgreSQL integration test skipped because `RBI_TEST_POSTGRES_URL` was not configured; release verification returned `RELEASE_VERIFY_OK` and the CLI restore reported `integrity: true`.
