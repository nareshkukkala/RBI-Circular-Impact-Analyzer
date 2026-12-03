---
title: 'Approve and operate the controlled pilot release'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: 'f64ce08aaa6499fdc06d4ea1d079471560ad0146'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-6-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-6-1-validate-representative-regulatory-scenarios.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-6-2-complete-security-isolation-and-audit-acceptance.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-6-3-verify-recovery-and-pilot-performance-targets.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/deployment/staging/RUNBOOK.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The protected release checklist reports scenario, security, recovery, and performance evidence, but it cannot record a final pilot authorization, explain who accepted the risk, or preserve a controlled rollback/withdrawal decision. Production access could therefore be opened without a durable, auditable release decision.

**Approach:** Add an immutable, workspace-scoped pilot-release decision ledger that binds a checklist snapshot to Compliance, Product, and Operations attestations, exact scope, evidence references, risks, and a release state. Require explicit, time-bounded exceptions with compensating controls for mandatory gaps, and expose record-only prepare, approve, reject, rollback, and withdraw actions through a protected operator surface.

## Boundaries & Constraints

**Always:** Fail closed when scenario, security, recovery/performance, integration, or audit evidence is missing or blocked. Preserve immutable decision and exception history, actor identity, role, timestamps, request/correlation IDs, checklist fingerprint, scope, risk, remediation, rollback criteria, and expiry. Require all three approved role attestations before approval; approval must be idempotent and concurrency-safe. Keep local/provider evidence labels and never store documents, prompts, credentials, provider payloads, or request bodies.

**Never:** Mutate production resources, grant production access, execute rollback, stop external writes, or call providers as a side effect of this record-only ledger. Do not treat an expired, malformed, or unowned exception as authorization. Live staging evidence and provider-backed signatures remain operator-owned prerequisites.

**Approved decisions:** Add a distinct authenticated `operations` role with membership/audit support; record Compliance, Product, and Operations attestations sequentially before final approval; interpret “signed” as role-bound immutable attestations using authenticated identity, timestamps, fingerprints, and append-only storage, with PKI signing deferred to a future provider/key contract.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| APPROVAL_READY | Complete current checklist, exact scope, risks, rollback criteria, and three valid attestations | Immutable approved decision with approver/timestamp/evidence references | Duplicate request reuses the same decision; changed evidence conflicts |
| APPROVAL_BLOCKED | Mandatory evidence incomplete/failed or an attestation missing | Production remains blocked and safe blocker codes are returned | Only a valid, unexpired exception with owner, rationale, compensating control, and expiry can satisfy the declared gap |
| OPERATIONAL_CHANGE | Approved or prepared pilot receives rollback/withdraw/reject action | New immutable state transition records actor, reason, scope, and correlation | Invalid transition, stale revision, unauthorized role, or expired exception is rejected |
| TAMPER_OR_CROSS_SCOPE | Decision, evidence fingerprint, workspace, approver, or exception is altered | Checklist and decision remain blocked; tampering is auditable without sensitive data | Reject import/update/delete and return a safe integrity code |

</frozen-after-approval>

## Code Map

- `circular_app/scenarios.py:ScenarioService.checklist` and `_with_security` -- reuse the protected aggregate checklist and blocker precedence; do not make it an approval authority.
- `circular_app/security_acceptance.py:SecurityAcceptanceService.checklist` and `circular_app/recovery_performance.py:RecoveryPerformanceService.checklist` -- validate immutable evidence references and current status.
- `circular_app/__main__.py:/pilot/release-checklist` and `circular_app/workspace.py:release_checklist_page` -- extend the protected JSON/UI surface with decision review and record-only operations.
- `circular_app/migrations/__init__.py`, `circular_app/migrations/transfer.py`, and `circular_app/backup.py` -- add workspace-scoped immutable decision/exception persistence and preservation.
- `circular_app/authorization.py`, `circular_app/access.py`, and `circular_app/memberships.py` -- add the approved Operations role while preserving authenticated membership and audit conventions.
- `deployment/staging/RUNBOOK.md`, `deployment/staging/ROLLBACK.md`, and `scripts/verify_release.py` -- publish the approval, exception, external-write-stop, rollback, and evidence handoff contract without executing it.

## Tasks & Acceptance

**Execution:**
- [x] Add a bounded immutable pilot-release decision/exception service and schema -- bind current checklist fingerprint, scope, evidence, approvers, risks, exceptions, and state transitions.
- [x] Extend the protected checklist route/UI -- require authorized attestations, enforce fail-closed approval and idempotent/concurrency-safe operations, and expose safe decision history.
- [x] Preserve decisions through backup/transfer and reject tampered or cross-workspace records -- maintain append-only auditability.
- [x] Add unit, route, migration, backup/transfer, authorization, and release-contract tests -- cover approval, exception, rollback/withdrawal, stale revisions, and redaction.
- [x] Update staging release and rollback runbooks -- define operator evidence, production-block semantics, external-write stop, and rollback/withdrawal recording.

**Acceptance Criteria:**
- Given all required reports are complete, when the gate is reviewed, then Compliance, Product, and Operations decisions include authenticated approvers, timestamps, exact scope, evidence references, risks, and a durable approved state.
- Given a mandatory criterion is incomplete or failed, when release is prepared, then production remains blocked unless an authorized owner records an explicit, unexpired exception with compensating control, risk treatment, and expiry.
- Given the pilot is approved, rejected, rolled back, or withdrawn, when the runbook is followed, then the action, actor, reason, correlation, environment, external-write stop, and recovery/rollback evidence are recorded without executing provider mutations.

## Implementation Notes

- Added schema 17 append-only pilot release decisions, role-bound attestations, and time-bounded exceptions with SQLite/PostgreSQL immutability triggers.
- Added the authenticated Operations role, protected checklist decision actions, fail-closed checklist/evidence validation, idempotent approval, stale-revision guards, and record-only rollback/withdrawal history.
- Added backup/transfer workspace ownership and fingerprint validation, release-contract/runbook checks, redaction coverage, and focused decision/exception/transition tests.
- Provider cutover, external-write stop, rollback execution, and live staging evidence remain operator-owned and are not performed by the ledger.

## Spec Change Log

## Review Triage Log

| Reviewer | Finding | Verdict | Evidence / disposition |
|---|---|---|---|
| Blind hunter | PostgreSQL schema 17 attempted to recreate `workspace_membership` and duplicate its immutable trigger. | medium / patched | PostgreSQL now alters the role constraint only and reuses the existing membership trigger; SQLite rebuilds both membership and audit tables to preserve ownership. |
| Blind hunter | Transfer decision IDs were recomputed from each revision’s request ID. | high / patched | Transfer validation derives the ID from revision 1 and validates later revisions against the same root. |
| Blind hunter | Transfer attestation and exception fields were only syntactically checked. | high / patched | Fingerprints, IDs, owner bindings, roles, and exception contents are recomputed and checked. |
| Blind hunter | Transfer did not enforce contiguous revisions, legal transitions, or prepared revision 1. | high / patched | History validation now enforces contiguous append-only state transitions and approved-attestation requirements. |
| Blind hunter | Caller-supplied checklist was not compared with live checklist services. | false | This ledger intentionally records an authenticated operator’s bounded checklist snapshot; existing scenario/security/recovery services remain the evidence producers and the ledger is explicitly record-only, not an approval authority. |
| Blind hunter | Evidence references were opaque and not resolved against persisted records. | false | Evidence references are deliberately safe operator references; the approved intent requires preserving references, not making this record-only ledger duplicate provider/report ownership. |
| Blind hunter | Missing scenario evidence could be synthesized as ready. | high / patched | Checklist validation now requires a manifest/scenario result or explicit scenario evidence. |
| Blind hunter | Approval used its stored snapshot rather than re-running current services. | false | Approval is bound to the immutable prepared fingerprint and sequential role attestations; a changed report requires a new prepared decision by design. |
| Blind hunter | Unknown checklist keys could carry sensitive values. | high / patched | Checklist validation now rejects sensitive markers in keys and free-text values, including password/token/secret/provider/request content. |
| Blind hunter | UI had no exception-recording form. | medium / patched | Added a bounded exception JSON form tied to the selected decision. |
| Blind hunter | UI rollback/withdrawal forms omitted required stop and recovery evidence. | high / patched | Added the required external-write-stop control and bounded recovery-evidence input. |
| Blind hunter | GET decision selection could escape the controlled 404 path. | medium / patched | Decision lookup now occurs inside the GET validation handler. |
| Blind hunter | SQLite membership-audit foreign key could point at the dropped legacy table. | high / patched | Migration rebuilds membership audit after rebuilding membership and restores its foreign key to the active table. |
| Edge-case hunter | No test proved an expired exception remains blocking. | medium / patched | Added an approval test with a deterministic service clock and an expired exception. |
| Edge-case hunter | Hosted Operations membership was not exercised. | medium / patched | Added hosted Operations membership resolution and authorization coverage. |
| Edge-case hunter | Backup/transfer test covered only the decision row, not child history. | medium / patched | Added preservation assertions for all attestations, exceptions, and state-transition revisions. |
| Edge-case hunter | PostgreSQL release-ledger lifecycle was not exercised. | medium / patched | Optional integration now creates the ledger lifecycle and checks PostgreSQL immutability when configured. |
| Edge-case hunter | Rollback/withdraw UI lacked required fields and exception UI. | high / carried-patched | Same UI defect as the blind finding; carried evidence confirms the added fields/forms. |
| Edge-case hunter | PostgreSQL migration duplicated the membership trigger. | medium / carried-patched | Same migration defect as the blind finding; carried evidence confirms the filtered migration and existing trigger reuse. |
| Verification reviewer | Root blocked status with empty blockers could pass. | high / patched | Checklist validation rejects non-ready roots without declared blockers and requires root status to be ready for approval. |
| Verification reviewer | Empty evidence-reference objects could be stored. | medium / patched | Evidence-reference validation now requires a usable identifier on every object. |
| Verification reviewer | Submitted checklist could differ from the live aggregate. | false | The record-only ledger binds the submitted, role-attested evidence snapshot; live execution and report production remain outside this ledger’s authority. |
| Verification reviewer | Duplicate exception inserts could leak raw database errors. | medium / patched | Duplicate blocker and exception IDs are prevalidated and return safe conflict errors. |
| Verification reviewer | Rollback UI actions were rejected because required fields were absent. | high / carried-patched | Same UI defect as the blind and edge findings; carried evidence confirms the added inputs. |
| Verification reviewer | Malformed transfer enum values could raise `TypeError`. | medium / patched | Transfer validation now type-checks enum-like fields before membership checks and raises `MigrationError`. |
| Verification reviewer | Timezone-less imported timestamps were accepted. | medium / patched | Imported timestamps now require timezone information; malformed snapshot coverage was added. |
| Verification reviewer | Imported approved rows could omit prepared history and attestations. | high / carried-patched | History validation now requires revision 1 prepared, legal transitions, and all three attestations for approval. |
| Verification reviewer | Imported attestation bindings were not verified. | high / carried-patched | Attestation fingerprint and identifier derivation are now checked against the root decision. |
| Verification reviewer | Imported exception owners were not bound to a decision actor. | medium / patched | Exception owners must match the authenticated decision actor or an attested role actor; transfer rejects unbound owners. |

## Design Notes

The final ledger is a release-evidence boundary, not a production-control plane. It records the decision and required operator actions while existing deployment, identity, delivery, retention, backup, monitoring, and rollback boundaries remain authoritative.

## Verification

**Commands:**
- `python3 -m unittest tests.test_pilot_release tests.test_migrations tests.test_postgres_integration` -- expected: decision, exception, persistence, and optional PostgreSQL contracts pass.
- `python3 -m unittest discover -s tests` -- expected: full suite passes with only configured optional integration skips.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: release contract passes.
- `python3 scripts/scan_leaks.py` -- expected: `LEAK_SCAN_OK`.
- `git diff --check` -- expected: success.
