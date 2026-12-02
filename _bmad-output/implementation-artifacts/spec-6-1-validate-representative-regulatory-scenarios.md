---
title: 'Validate representative regulatory scenarios'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '43f4df2023ba701f370d2d6c5432d7aa2fe308cd'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-6-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-5-4-reconcile-uncertain-jira-outcomes-safely.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The assessment workflow has strong per-revision evidence, approval, export, and Jira gates, but the pilot has no controlled representative scenario corpus, end-to-end validator, or aggregate release checklist. It therefore cannot prove that invalid or unsupported regulatory claims remain blocked across the complete workflow.

**Approach:** Add a versioned, workspace-scoped scenario manifest and append-only scenario-run results that exercise existing assessment gates from source through handoff. Generate a safe release checklist that reports traceability, unsupported-claim counts, and unresolved blockers without weakening existing approvals or performing unapproved external writes.

## Boundaries & Constraints

**Always:** Pin each scenario to its fixture/assessment revision and source, record bounded expected and observed outcomes, preserve actor/timestamp/correlation metadata, link evidence to anchors/applicability/gaps/approvals/exports/handoffs, and fail closed when a required scenario is unresolved or an unsupported claim reaches approval/export. Keep reports content-safe and workspace-authorized.

**Never:** Treat a scenario result as a regulatory certification, silently approve or export a blocked assessment, mutate historical assessment evidence, include source or PRD text in telemetry/checklists, create live Jira issues without an explicit approved integration path, or replace the existing per-assessment gates with aggregate-only logic.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| REPRESENTATIVE_PASS | Valid RBI/NPCI fixture and approved assessment with traceable evidence | Run records source, anchors, applicability, gaps, approvals, export, and handoff results; checklist marks the case passed | Missing pin or trace link makes the case unresolved |
| ABSTENTION_CASE | Invalid citation, unavailable document, unknown date, conflict, scan/table limitation, missing annexure, or inadequate evidence | Existing workflow blocks approval/export and the result records the blocker code and next action | Any accidental approval/export fails the run and blocks the checklist |
| UNSUPPORTED_CLAIM | Draft contains a claim without a valid pinned anchor or required evidence | Claim may remain a draft finding, but approved/exported unsupported count must remain zero | Fail closed; do not repair or delete the claim silently |
| INCOMPLETE_RUN | Required scenario, assessment revision, or handoff evidence is absent/stale | Checklist is incomplete and names the scenario and safe blocker | No green release status; report only bounded diagnostics |
| REPEAT_RUN | Same manifest version and pinned scenario inputs are run again | Reuse or append an idempotent result without changing historical evidence | Reject conflicting manifest/input identity |

</frozen-after-approval>

## Open Questions

- CORPUS_SOURCE — options: checked-in synthetic RBI/NPCI fixtures (deterministic local gate) / operator-supplied manifest of authorized historical documents (higher fidelity, requires controlled inputs)
- CORPUS_SIZE — options: minimum representative set covering every named abstention class (fast, explicit coverage) / the PRD’s proposed 40-assessment held-out benchmark (stronger evidence, larger operational fixture)
- RESULT_SURFACE — options: append-only persisted results plus downloadable JSON checklist (audit-friendly and automatable) / generated report only (smaller change, no durable run history)
- HANDOFF_SCOPE — options: CSV/Jira preview and dry-run only (no provider side effects) / authorized Jira sandbox writes included (higher confidence, requires credentials and cleanup)
- EXCEPTION_POLICY — options: every unresolved scenario blocks Story 6.1 and exceptions remain for Story 6.4 / allow an authorized exception record here (earlier flexibility, more release-state complexity)
- OPERATOR_SURFACE — options: protected `/pilot` checklist view plus CLI/JSON export (existing operator path) / a new dedicated release-gate page and command (clearer separation, more surface area)

## Code Map

- `circular_app/scenarios.py` -- scenario manifest validation, deterministic run orchestration, bounded result aggregation, and unsupported-claim checks.
- `circular_app/migrations/__init__.py`, `circular_app/migrations/transfer.py`, and `circular_app/backup.py` -- persist and preserve immutable manifests/results with workspace isolation.
- `circular_app/workflow.py`, `circular_app/__main__.py`, and `circular_app/workspace.py` -- expose pinned assessment evidence and the protected checklist/report surface without changing approval authority.
- `circular_app/pilot.py` and `circular_app/telemetry.py` -- project safe scenario counts and emit only bounded run identifiers/outcomes.
- `tests/test_scenarios.py`, workflow/e2e tests, migration/backup/transfer tests, and release tests -- cover coverage, abstention, traceability, authorization, idempotency, redaction, and no-write handoffs.

## Tasks & Acceptance

**Execution:**
- [x] `circular_app/scenarios.py` -- implement versioned manifest validation, scenario execution, traceability checks, blocker aggregation, and zero-unsupported gate -- prove representative workflows fail closed.
- [x] `circular_app/migrations/*` and `backup.py` -- add immutable workspace-scoped scenario manifest/run persistence and round-trip validation -- retain release evidence.
- [x] `workflow.py`, `__main__.py`, `workspace.py`, `pilot.py`, and `telemetry.py` -- expose authorized checklist/report projections and safe metrics -- make the gate usable without changing approval authority.
- [x] Tests and fixtures -- cover all matrix cases, cross-workspace denial, stale pins, repeat runs, redaction, and no external Jira side effects -- prevent unsafe release claims.

**Acceptance Criteria:**
- Given the agreed corpus and pinned fixtures, when validation runs, then source, anchors, applicability, gaps, evidence, approvals, exports, and handoffs are recorded per scenario.
- Given an invalid citation, unavailable document, unknown/conflicting date, missing annexure, scan/table limitation, or inadequate evidence, when validation runs, then the affected scenario remains blocked and cannot be approved or exported.
- Given the completed scenario set, when the checklist is generated, then it reports zero unsupported approved/exported claims and identifies every incomplete or unresolved scenario as a blocker.
- Given a stale revision, missing authorization, or conflicting repeated run, when validation is requested, then no cross-workspace data or external write occurs and a safe diagnostic is returned.

## Implementation Notes

- Added schema 14 immutable `scenario_manifest` and `scenario_run` records with SQLite/PostgreSQL migration definitions, transfer validation, and backup/restore preservation.
- Added content-safe manifest validation, source/anchor/applicability/gap/evidence/approval/export/handoff trace projections, unsupported-claim counting, idempotent runs, entity-scoped reads, and protected HTML/JSON checklist routes.
- Hardened imported scenario identity/fingerprint checks, malformed-payload handling, numeric bounds, duplicate-manifest rejection, workspace-safe run IDs, and append-only history tests.
- Live RBI/NPCI and design-partner corpus execution remains external evidence; local fixtures validate the fail-closed contract without live provider writes.
- Verification completed: 268 tests passed with 1 optional PostgreSQL test skipped; compilation, manifest JSON validation, diff checks, and `RELEASE_VERIFY_OK` all passed.

## Spec Change Log

## Review Triage Log

- `false` — The reviewer claimed real workflow approvals lack `revision`; `Workflow.mutate` stamps approval decisions with the committed revision before insertion, and the existing workflow tests cover revision-pinned approvals.
- `patch` — Export rows from legacy or malformed payloads could compare `None` numerically; export filtering now accepts only bounded integer revisions and the scenario shape guard fails closed.
- `false` — Earlier approval/export revisions are intentional for non-mutating export revisions; material `revise`/`repin` changes clear approvals and downstream eligibility before a scenario can pass.
- `patch` — Historical Jira intents could satisfy a later scenario revision; handoff evidence now requires the pinned revision, with an explicit export-only projection for the immediately related non-mutating export revision.
- `patch` — Checklist aggregation previously trusted row count; it now validates declared scenario IDs, expected outcomes, and fingerprints against the immutable manifest.
- `patch` — Transfer validation previously accepted arbitrary scenario IDs and traces; imports now validate the manifest semantics, run fingerprint, required trace states, and bounded unsupported counters.
- `patch` — Scenario trace output lacked safe evidence identity; it now carries source/version/digest/parse pins, anchor IDs, gap IDs, approval revisions, export revisions, and handoff IDs without source content.
- `patch` — Malformed assessment payload shapes could raise runtime errors; scenario evaluation now returns an incomplete safe result.
- `patch` — Identical cross-workspace runs could collide on the global run ID; the workspace key is now included in the digest input.
- `patch` — A pinned assessment could omit its source pin; manifests now require `source_id` whenever an assessment revision is supplied.
- `patch` — RBI/NPCI labels and blocked cases were underconstrained; manifests now require matching issuer metadata and blocker expectations for blocked/incomplete abstention and unsupported scenarios.
- `patch` — Unsupported post-approval proposals were counted as approved/exported claims; counts now use approved obligation records and export evidence only.
- `patch` — The authenticated checklist route, append-only triggers, and backup/restore scenario records lacked regression coverage; focused HTTP, mutation-rejection, and backup tests were added.
- `defer` — Behavior-specific live scans, tables, annexures, conflicting facts, and design-partner corpus evidence cannot be supplied by this local workspace; authorized RBI/NPCI fixtures and partner replay remain external pilot evidence tracked in `deferred-work.md`.
- `defer` — PostgreSQL scenario DDL and trigger behavior remain dependent on the optional configured integration URL; SQLite migration/transfer/backup coverage passes locally and the managed-database rehearsal remains deployment evidence.
- `false` — Missing assessment pins are intentionally classified as `incomplete`, matching the matrix’s incomplete-run case; an assessment whose source is unavailable is classified as `blocked`.

## Design Notes

The scenario runner should compose existing workflow gates rather than duplicate their policy. The aggregate checklist is evidence about pilot readiness, not a new approval authority; Story 6.4 consumes it for the final release decision.

## Verification

**Commands:**
- `python3 -m unittest tests.test_scenarios tests.test_workflow tests.test_review_delivery_e2e tests.test_migrations tests.test_backup tests.test_release` -- expected: scenario, traceability, persistence, authorization, and release-contract tests pass.
- `python3 -m unittest discover -s tests` -- expected: full suite passes.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: release verification succeeds without provider side effects.
- `git diff --check` -- expected: success.

**Manual checks (if no CLI):**
- Confirm the checklist exposes scope, revision, evidence state, blockers, and next actions while containing no source/PRD text; confirm the dry-run handoff cannot create a Jira issue.
