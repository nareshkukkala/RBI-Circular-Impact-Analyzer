---
title: 'Record the production platform contract'
type: 'feature'
created: '2026-12-01'
status: 'done'
route: 'dispatch'
baseline_commit: '6a7c252afb396cc3debc96355f6de220a3d6b595'
review_loop_iteration: 0
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-1-context-phase2.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Production deployment work cannot proceed safely while hosting, data, identity, worker, ingress, and recovery choices remain implicit. The MVP currently documents a local WSGI runtime but has no approved platform contract for a controlled pilot.

**Approach:** Record one explicit, verifiable contract for the Phase 2 pilot environment, including service choices, region and environment boundaries, operational targets, ownership, and validation evidence. This story records decisions; later stories implement them.

**Decisions:** Use AWS `ap-south-1` (Mumbai); use managed PostgreSQL; use encrypted S3-compatible object storage; use OIDC-compatible hosted identity; use a managed queue and worker service; use pinned Gunicorn behind approved TLS ingress; use a pilot recovery baseline of RPO 24 hours and RTO 4 hours.

## Boundaries & Constraints

**Always:** Preserve the modular-monolith ownership boundaries; keep development, staging, and production credentials and data separate; require encrypted transport; define RPO/RTO, retention, tenant isolation, and verification owners; keep customer documents and credentials out of standard telemetry.

**Never:** Deploy services, migrate data, create external accounts, enable Jira writes, select a provider without an approved decision, or weaken current authorization and evidence-pinning rules in this story.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| COMPLETE_CONTRACT | All platform choices and operational targets approved | A versioned contract names every required service, boundary, owner, and verification method | Missing decision remains an explicit blocker |
| PROVIDER_GAP | Selected provider lacks a required capability | Contract records the gap, impact, owner, and decision deadline | Pilot cannot claim readiness for the affected capability |
| CONFLICTING_CHOICE | Planning artifacts disagree on a service or boundary | Contract records the resolved decision and source of authority | Unresolved conflict blocks downstream implementation |

</frozen-after-approval>

## Code Map

- `_bmad-output/planning-artifacts/phase-2-epics.md` -- approved Epic 1 stories, requirements, open decisions, and dependency flow.
- `_bmad-output/implementation-artifacts/epic-1-context-phase2.md` -- distilled deployment constraints and cross-story dependencies.
- `_bmad-output/planning-artifacts/architecture/architecture-RBI Circular Impact Analyzer-2026-11-29/ARCHITECTURE-SPINE.md` -- deployment isolation, telemetry, storage, worker, and authorization invariants.
- `README.md` -- current local runtime and production WSGI boundary; reuse its explicit development-versus-production distinction.
- `circular_app/wsgi.py` and `circular_app/config.py` -- existing production entrypoint and fail-closed environment contract that later deployment stories must preserve.

## Tasks & Acceptance

**Execution:**
- [x] `_bmad-output/implementation-artifacts/platform-contract-phase2.md` -- create the versioned production platform contract -- make all service, region, environment, ownership, and verification decisions explicit.
- [x] Record operational targets and release gates -- make retention, RPO/RTO, tenant isolation, telemetry safety, and health validation measurable.
- [x] Update the Phase 2 tracker after approval -- keep the contract linked to Story 1.1 and do not alter the Phase 1 tracker.

**Acceptance Criteria:**
- Given the Phase 2 pilot scope, when the contract is reviewed, then every platform choice required by Stories 1.2–1.4 has one recorded decision, owner, and verification method.
- Given a provider or service gap, when the contract is finalized, then the gap is explicit and blocks only the affected downstream capability.
- Given the contract is approved, when a developer starts Story 1.2, then the developer can select dependencies and deployment targets without inventing platform decisions.

## Implementation Notes

- Added version 1.0.0 of the Phase 2 platform contract with AWS `ap-south-1` targets, managed data/queue/worker services, hosted OIDC boundary, pinned Gunicorn behind managed TLS ingress, environment separation, ownership, verification evidence, and measurable release gates.
- Recorded AWS service-selection, OIDC provider, database sizing/version, and customer-specific retention/data-use terms as explicit scoped gaps. These block only the affected production capability and do not silently introduce unapproved providers.
- Added focused contract tests and updated only the Phase 2 tracker; the Phase 1 tracker remains unchanged.

## Verification

**Commands:**
- `python3 -m unittest tests.test_platform_contract` -- expected: all COMPLETE_CONTRACT, PROVIDER_GAP, and CONFLICTING_CHOICE contract checks pass.
- `python3 -m unittest discover -s tests` -- expected: all existing and contract tests pass.
- `python3 -m compileall -q circular_app tests` -- expected: no compilation errors.
- `rg -n "Hosting|Region|Database|Object|Identity|Queue|WSGI|RPO|RTO|Owner|Verification" _bmad-output/implementation-artifacts/platform-contract-phase2.md` -- expected: every required contract dimension is present.
- `git diff --check` -- expected: no whitespace errors.

**Manual checks:**
- Confirm the contract does not contain credentials, provider tokens, customer document content, or unresolved implicit choices.

**Results:** Focused contract tests passed (4 tests); the full suite passed (89 tests); compilation and `git diff --check` passed. The contract names all required platform dimensions and owners, explicitly scopes provider gaps, and records conflict authority. Phase 2 Story 1.1 is linked in `done` status.

## Review Triage Log

| Verdict | Finding | Evidence / route |
|---|---|---|
| medium → patch | AWS product names could be read as unapproved provider selections, contrary to the story boundary. | Contract entries now label AWS service mappings as non-binding implementation targets and add a scoped provider-selection gap that blocks only Story 1.3 provisioning. |
