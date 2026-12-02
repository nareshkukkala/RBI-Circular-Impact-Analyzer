---
title: 'Enforce isolation across application and background access'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: 'd2eb0c97094758cda871adc2fde759f8df1730c6'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-3-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/planning-artifacts/phase-2-epics.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 3.2 resolves current membership for request routes, but service methods, artifact access, exports/deep links, and future background execution do not yet share one fail-closed workspace and entity authorization boundary. Several workspace-owned tables also lack explicit ownership, so a shared database could permit cross-workspace reads or writes.

**Approach:** Introduce a reusable authorization context and enforce it at application, service, artifact, export/link, and background-execution boundaries. Recheck current membership and the requested entity/revision at each protected operation, preserve generic denials, and add two-workspace isolation tests without weakening the existing role/action and content-safety rules.

**Decisions:** Add an explicit active-workspace selector for identities belonging to multiple workspaces. Add and migrate explicit workspace ownership for `source`, `catalog_revision`, `pilot_observation`, and related workspace-owned data, including query and transfer compatibility. Add a reusable background authorization envelope with execution-time membership revalidation; leave durable job persistence and worker execution to Epic 4.

## Boundaries & Constraints

**Always:** Require verified identity, current active membership, workspace, entity grant, role/action authorization, and any pinned revision before protected access. Make scope mismatches fail closed and avoid revealing unauthorized existence, document content, claims, or raw artifact keys. Keep Story 3.1 token verification/revocation, Story 3.2 membership immutability/role semantics, artifact integrity/encryption, workflow action rules, and CSV/Jira content-safety behavior intact. Record only safe correlation/denial telemetry.

**Never:** Trust client-supplied workspace or entity identifiers, rely only on route-level checks, bypass service checks through direct storage APIs, silently broaden a grant after membership revocation, or implement durable job persistence/worker execution in this story.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| AUTHORIZED_REQUEST | Verified identity, current membership, permitted workspace/entity/action | Protected read or mutation succeeds in the selected scope | N/A |
| REVOKED_OR_STALE_MEMBERSHIP | Valid token but inactive/current membership no longer permits the operation | Request, export, deep link, or job execution is denied | Generic 404/403 boundary; no protected existence leak |
| CROSS_WORKSPACE_SCOPE | Context workspace differs from route, record, artifact, or job envelope | No read, write, export, or artifact retrieval crosses the boundary | Fail closed with safe denial telemetry |
| PINNED_REVISION_MISMATCH | Authorized entity but requested revision is missing, stale, or outside the permitted scope | Operation does not fall back to another revision | Generic not-found/conflict response |
| FORGED_ARTIFACT_KEY | Caller supplies a key whose encoded scope differs from the authorization context | Direct storage access is rejected; no object is returned or written | Safe artifact-scope error |
| FUTURE_JOB_EXECUTION | Job carries an approved authorization context but membership/entity access changed before execution | Execution revalidates current access and refuses stale work | Safe terminal denial; no document payload in logs |

</frozen-after-approval>

## Code Map

- `circular_app/__main__.py:275-372, 502-513, 631-636, 699-729` -- request authentication, membership resolution, protected deep links, export/report paths, and artifact HTTP access; reuse boundary/error behavior but remove route-only assumptions.
- `circular_app/access.py:19-45` and `circular_app/memberships.py:180-252` -- existing permit checks and current membership resolution; preserve semantics and expose reusable context inputs.
- `circular_app/sources.py:261-426` -- source reads, saves, and PDF extraction; require the authorization context and scope artifact operations.
- `circular_app/workflow.py:48-303` -- assessment records/history/mutations/Jira; add workspace/entity/revision filtering without changing the existing action matrix.
- `circular_app/catalog.py:115-185` and `circular_app/pilot.py:38-105` -- currently workspace-free catalog and pilot access; apply the selected ownership strategy and context checks.
- `circular_app/artifacts.py:31-312` -- artifact scopes, storage methods, reads, and records; reject forged or mismatched scope keys at the trusted boundary.
- `circular_app/migrations/__init__.py:10-370` -- schema and migration registry; extend only if ownership columns/constraints are selected.
- `circular_app/backup.py:145-377` and transfer/retention callers -- preserve workspace-filtered backup/restore behavior and make selected ownership changes round-trip safely.
- `tests/test_intake.py`, `tests/test_memberships.py`, `tests/test_artifacts.py`, `tests/test_review_delivery_e2e.py`, `tests/test_workflow.py` -- extend with two-workspace, two-entity, role, revocation, forged-key, export/link, and future-job-envelope cases.

## Tasks & Acceptance

**Execution:**
- [x] Add a reusable authorization context/guard and safe denial contract at request and service boundaries.
- [x] Enforce context in source, workflow, catalog, pilot, artifact, export, and deep-link access paths; recheck current membership and pinned revisions.
- [x] Implement the selected workspace model and ownership/migration strategy, including backup/transfer compatibility where affected.
- [x] Implement the selected background authorization envelope and execution-time recheck without silently adding unapproved queue scope.
- [x] Add the full isolation matrix tests and update production/runbook documentation with observable denial and recovery evidence.

**Acceptance Criteria:**
- Given two workspaces and two entities, when an identity or service call uses the other workspace/entity context, then no protected record, artifact, export, deep link, or mutation is returned or changed.
- Given membership or entity access is revoked after a link/export/job is created, when it is consumed, then current authorization is rechecked and the operation fails closed.
- Given a caller supplies a mismatched artifact key or scope, when storage is accessed, then the operation is rejected without object access or persistence.
- Given an authorized request, when the existing workflow role/action and content-safety rules allow it, then behavior remains unchanged and the audit/correlation evidence remains safe.

## Implementation Notes

- Added `circular_app.authorization` with explicit workspace selection, current-membership revalidation, generic denial evidence, and a non-durable background authorization envelope.
- Added workspace ownership/backfill and workspace-filtered service access for sources, catalog revisions, pilot observations, and workflow revisions; transfer and backup paths preserve selected ownership.
- Kept queue persistence and worker execution out of scope; the envelope is only an application-created authorization fact that must be revalidated at execution time.

## Review Triage Log

- [patch] Envelope reauthorization did not bind the stored role or validate serialized field types; role binding and field validation were added, with focused envelope tests.
- [patch] Local/service and workflow actor-role mismatches could bypass the intended role boundary; service guards now bind the requested action to the current context role.
- [patch] Artifact scope parsing accepted arbitrary suffixes and read/write calls did not consistently propagate context; full scope/key validation and storage-context propagation were added.
- [patch] Catalog original bytes were not entity-checked; original access now revalidates the record entity.
- [patch] Workflow history filtering checked only the newest row; returned revisions are now checked against the current entity and pinned revision.
- [patch] Membership entity discovery could inspect other workspaces; discovery now filters by workspace and legacy-null ownership rules.
- [patch] PostgreSQL source and pilot uniqueness remained global; workspace-scoped uniqueness indexes were added during ownership migration.
- [patch] Legacy transfer rows were validated before ownership backfill; supported legacy shapes are normalized before validation/import.
- [patch] Source HTTP handlers omitted authorization context; save, link, extraction, read, and supplied-URL paths now pass the request context.
- [patch] Selected-workspace backup/transfer filtering lacked regression coverage; multi-workspace selected-export assertions were added.
- [patch] Artifact context mismatch behavior lacked focused tests; local and adapter read/write mismatch cases were added.
- [patch] Pinned revision preservation lacked an assertion; the isolation matrix now checks revision retention and mismatch denial.
- [patch] Workspace selection was only available through a non-user-visible header; a CSRF-protected server-rendered selector, secure cookie, and HTTP-level test were added.
- [defer] An unsigned portable envelope could be forged by a future queue caller; the current envelope is explicitly not a grant and durable job issuance/worker trust belongs to Epic 4. That story must bind envelope issuance to an authenticated job submitter and durable queue boundary.

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass, including the new isolation matrix.
- `python3 -m unittest tests.test_isolation` -- expected: two-workspace, revocation, forged-scope, and stale-envelope checks pass.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m unittest tests.test_migrations tests.test_runtime tests.test_staging_deployment` -- expected: migration, runtime, and staging checks pass.
- `python3 scripts/verify_release.py` -- expected: `RELEASE_VERIFY_OK`.

**Manual checks (if no CLI):**
- Inspect a denied cross-workspace request, export/deep link, artifact access, and stale job envelope to confirm only safe status/correlation data is exposed.
