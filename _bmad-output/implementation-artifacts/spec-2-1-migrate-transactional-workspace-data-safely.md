---
title: 'Migrate transactional workspace data safely'
type: 'feature'
created: '2026-12-01'
status: 'done'
route: 'dispatch'
baseline_commit: '5c71fb4901923915ce1aa0bf8b0a702a6f48f5e1'
review_loop_iteration: 1
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-2-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/platform-contract-phase2.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-1-3-deploy-an-isolated-staging-environment.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Transactional state is currently created by independent modules through lazy SQLite DDL. That makes schema version, upgrade safety, managed PostgreSQL readiness, and preservation of reviewed evidence implicit rather than deployable controls.

**Approach:** Introduce one versioned migration boundary for workspace identity, source snapshots, catalog revisions, assessment revisions, pilot observations, and delivery/audit state. Make startup and release preflight validate the applied schema before serving traffic, preserve supported existing data during upgrade, and keep local SQLite development behavior available while the production adapter targets the approved managed relational service.

**Decisions:** Use PostgreSQL 16 through the managed relational path already represented in staging, while retaining SQLite for local development and deterministic unit tests. Include a tested SQLite-to-PostgreSQL export/import path for the current MVP file. Migration steps are immutable and recorded in a schema-history table; each step runs transactionally where the engine supports it and fails closed before application enablement. Existing owner modules continue to own their tables and commands; the migration runner is the sole schema creator. No data is deleted, rewritten in place, or silently re-associated with another workspace.

## Boundaries & Constraints

**Always:** Preserve source digests/raw bytes, parsed status, catalog versions, assessment revision payloads, approvals, exports, integration attempts, audit visibility, workspace scope, and actor identity. Keep development/test fixtures deterministic, keep sensitive content out of telemetry, and validate schema compatibility before readiness becomes healthy.

**Never:** Drop or truncate tables, use an ad-hoc `CREATE TABLE IF NOT EXISTS` path as the production schema mechanism, claim a completed live RDS migration without provider evidence, couple artifact bytes to this story's relational migration, or weaken authorization and revision checks.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|----------------------------|----------------|
| EMPTY_DATABASE | New SQLite/test or managed relational database | All required tables, indexes, constraints, and schema version are created | Partial migration rolls back and readiness remains unavailable |
| SUPPORTED_UPGRADE | Earlier supported schema containing source, catalog, assessment, pilot, and delivery/audit records | New migrations apply in order and every record, revision, approval, export, and attempt remains readable | Incompatible version blocks startup without destructive fallback |
| MIGRATION_RETRY | Migration interrupted before completion | Re-running is idempotent and resumes only from the recorded safe boundary | No duplicate history rows or partial enablement |
| SCHEMA_MISMATCH | App version requires a newer or incompatible schema | Liveness may remain process-level, but readiness returns safe `503` and release validation fails | Emit only a safe code and correlation ID |

</frozen-after-approval>

## Code Map

- `circular_app/migrations/` -- sole versioned schema creator, readiness contract, and SQLite/PostgreSQL transfer operator.
- `circular_app/sources.py` -- `Store` owns publication snapshots while using the central migration boundary.
- `circular_app/workflow.py` -- `Workflow` owns workspace identity and assessment revision transitions.
- `circular_app/catalog.py` -- `Catalog` owns profile/baseline revision data.
- `circular_app/pilot.py` -- `Pilot` owns benchmark observation state and PostgreSQL identity returns.
- `circular_app/database.py` -- managed PostgreSQL adapter, SQL compatibility, and workspace transaction serialization.
- `circular_app/wsgi.py`, `circular_app/config.py`, `circular_app/__main__.py` -- runtime database path, startup wiring, and readiness behavior.
- `tests/` -- current module-level schema creation and data-preservation fixtures to consolidate under the migration boundary.
- `deployment/staging/template.json` -- existing private PostgreSQL staging target and `RBI_DATABASE_HOST` contract.

## Tasks & Acceptance

**Execution:**
- [x] `circular_app/migrations/` and relational adapter -- define immutable schema versions and one migration runner for all owner tables.
- [x] `circular_app/config.py`, `circular_app/wsgi.py`, and readiness path -- select the production relational adapter, validate schema state before serving, and preserve local development behavior.
- [x] `tests/test_migrations.py` and existing module tests -- cover empty creation, supported upgrade, retry, preservation, mismatch, and authorization/audit continuity.
- [x] `README.md` and migration runbook -- document apply, validate, backup prerequisite, failure handling, and no-destructive-change rules.

**Acceptance Criteria:**
- Given an empty database, when migrations run, then the complete required schema and applied version are recorded before readiness succeeds.
- Given an earlier supported schema, when an upgrade runs, then source snapshots, assessment revisions, approvals, exports, audit history, and integration attempts remain preserved and readable.
- Given migration validation fails, when deployment checks run, then release is blocked and the application is not enabled against a partial schema.

## Implementation Notes

- Centralized schema version 1 covers all current transactional owner tables; SQLite remains the deterministic local/test engine and PostgreSQL 16 is the managed runtime path.
- Startup and readiness fail closed on missing tables, runtime columns, named indexes, migration history identity, or incomplete transactions. PostgreSQL writes use a transaction-scoped advisory lock for current `MAX(...) + 1` owner allocation paths.
- SQLite transfer is mode-0600, atomic, consistent-read, schema/type/JSON validated, conflict-safe, and supports operator-driven import into PostgreSQL with identity sequence repair.
- PostgreSQL driver packaging is pinned in the production lock; CI includes an optional live PostgreSQL 16 service contract test.

## Spec Change Log

## Review Triage Log

| disposition | finding | resolution |
|---|---|---|
| fixed | PostgreSQL transfer was rejected by the CLI; same-target export could overwrite the workspace. | Added `--import-snapshot` for `RBI_DATABASE_URL`, rejected ambiguous targets, rejected same resolved paths, and documented the exact operator command. |
| fixed | Migration rollback and post-commit validation were not atomic; connection failures could escape as tracebacks. | Guarded connection acquisition, begin explicitly, validate before commit, rollback partial DDL, and emit safe CLI codes. Added injected-failure coverage. |
| fixed | Upgrade and transfer coverage was too narrow; conflicts were silently ignored. | Added all-owner preservation fixtures, conflict rejection, required row shapes, JSON/evidence validation, atomic mode-0600 snapshots, and sequence repair. |
| fixed | Readiness did not check runtime columns, named indexes, or migration identity. | Expanded the readiness contract and added index-mismatch coverage. |
| fixed | PostgreSQL timestamp arithmetic and generated IDs diverged from SQLite behavior. | Use `TIMESTAMPTZ`, translate elapsed seconds correctly, serialize workspace write transactions, and use `RETURNING id` for source/pilot writes. |
| fixed | PostgreSQL behavior was only covered by string assertions. | Added a CI PostgreSQL 16 service and an integration contract covering migrate, transfer, sequence advancement, CRUD, and workflow history; local runs skip it when no database is configured. |
| defer | Live managed AWS staging migration, backup/restore evidence, and provider-native constraint drift detection require authorized infrastructure and belong to the remaining Epic 2 operational stories. | Recorded in `deferred-work.md`; this story supplies the local/CI contract and operator runbook without claiming live provider evidence. |

## Verification

**Commands:**
- `python3 -m unittest tests.test_migrations tests.test_runtime tests.test_workflow tests.test_intake` -- expected: migration, readiness, workflow, and source preservation tests pass.
- `python3 -m unittest discover -s tests` -- expected: full suite passes.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: no compilation errors.
- `git diff --check` -- expected: no whitespace errors.
- `python3 scripts/verify_release.py` -- expected: release/dependency/staging contract passes.
- `python3 -m unittest tests.test_postgres_integration` with `RBI_TEST_POSTGRES_URL` -- expected: live PostgreSQL 16 migration/transfer contract passes in CI.
