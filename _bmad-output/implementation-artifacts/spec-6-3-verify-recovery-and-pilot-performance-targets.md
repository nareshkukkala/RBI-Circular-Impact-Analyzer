---
title: 'Verify recovery and pilot performance targets'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 1
baseline_commit: 'ebc28ab9196d7057bea1b5f8b3e850830df908e6'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-6-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-2-4-back-up-and-restore-a-workspace.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-4-4-monitor-processing-health-and-performance.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-6-2-complete-security-isolation-and-audit-acceptance.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Backup/restore drills and processing monitoring exist independently, but the pilot gate cannot compare recovery and performance evidence with release targets. A release could therefore appear operationally healthy while RTO/RPO, readiness, latency, failure, retry, or manual-review gaps remain unowned and unblocked.

**Approach:** Add a bounded, workspace-scoped recovery/performance acceptance projection that combines immutable recovery-drill records, readiness/failure-injection outcomes, and the existing content-safe processing scorecard. Compare settled targets, preserve sample sizes and numerator/denominator data, and surface blockers with owner/remediation metadata in the protected release checklist. Local evidence remains clearly separate from live provider evidence.

## Boundaries & Constraints

**Always:** Preserve existing backup, migration, health, job, and monitoring boundaries. Record only safe identifiers, timestamps, measured values, target values, sample/cohort counts, status, failure code, owner, remediation, and correlation IDs. Treat unavailable or undersized cohorts as incomplete, not zero or passing. Keep a missed mandatory target blocking unless an authorized Story 6.4 exception later records risk treatment and expiry.

**Never:** Claim local SQLite, fixture, or synthetic load results as managed PostgreSQL/object-store/AWS or production evidence; store documents, prompts, credentials, provider payloads, or request bodies; mutate production or external systems; or make the recovery/performance projection a release-approval authority.

**Approved decisions:** Queue-delay and manual-review metrics are report-only until a release owner approves explicit thresholds; availability is validated through readiness and failure-injection probes without inventing an uptime SLO; evidence uses the existing minimum cohort of two with explicit local/provider labels while live load execution remains operator-owned.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| RECOVERY_PASS | Verified backup restore with measured RPO/RTO, integrity, readiness, and operator action | Evidence is recorded and target comparison is ready | Missing measurement or readiness evidence is incomplete/blocking |
| RECOVERY_FAILURE | Failure injection, tampered restore, unavailable dependency, or target miss | Safe failure code, owner/remediation, and blocking status are projected | No sensitive failure payload is persisted |
| PERFORMANCE_PASS | Representative text cohort with p50/p95, queue delay, errors, retries, and manual-review rates | Metrics retain cohort/numerator/denominator context and compare with targets | Fewer than the minimum cohort is unavailable/incomplete |
| PERFORMANCE_GAP | Target miss, unavailable metric, or undocumented recovery step | Exact safe metric/control, owner, remediation, and blocker are visible | No false green aggregate |

</frozen-after-approval>

## Code Map

- `circular_app/backup.py:281-399` -- records measured recovery-drill RPO/RTO, integrity, status, failure code, and operator action; preserve backup authentication and restore verification.
- `circular_app/monitoring.py:18-258`, `circular_app/pilot.py:1-190`, and `circular_app/telemetry.py:100-150` -- calculate content-safe draft, queue, failure, retry, manual-review, and lifecycle metrics with fixed thresholds and minimum cohort handling.
- `circular_app/__main__.py:675-730`, `circular_app/scenarios.py:505-560`, and `circular_app/workspace.py:546-580` -- protected release checklist projection and JSON/UI surface to extend without approval authority.
- `circular_app/migrations/*`, `circular_app/backup.py`, and `circular_app/migrations/transfer.py` -- schema, backup, and transfer contracts for any immutable acceptance evidence.
- `tests/test_backup.py`, `tests/test_monitoring.py`, `tests/test_pilot.py`, `tests/test_runtime.py`, and `tests/test_review_delivery_e2e.py` -- existing recovery, readiness, metric, redaction, and checklist coverage to extend.
- `deployment/staging/RUNBOOK.md`, `deployment/migrations/RUNBOOK.md`, `scripts/verify_release.py`, and `scripts/scan_leaks.py` -- operator/provider boundary and deterministic release checks.

## Tasks & Acceptance

**Execution:**
- [x] Add bounded recovery/performance evidence validation and aggregate target comparison -- keep missing, failed, and unavailable evidence fail-closed.
- [x] Persist and preserve any new acceptance evidence through migration, transfer, and backup/restore -- retain workspace ownership and immutability.
- [x] Project recovery/performance status into the protected release checklist and safe telemetry -- expose owners, remediation, scope, and correlations.
- [x] Extend recovery, failure-injection, performance, redaction, route, and release-contract tests and runbook checks -- prevent false green pilot readiness.

**Acceptance Criteria:**
- Given a verified recovery drill, when the gate is generated, then RPO, RTO, integrity, readiness, operator action, and target comparison are visible with safe evidence.
- Given a failure injection, target miss, missing readiness step, or unavailable dependency, when the gate is generated, then status is blocked/incomplete with an owner, remediation, and safe failure code.
- Given representative processing evidence, when the gate is generated, then p50/p95 draft time, queue delay, errors, retries, manual-review rate, and cohort/numerator/denominator context are compared with settled targets.
- Given local or provider evidence, when it is projected, then its source is labelled and local fixtures never claim live provider or production readiness.

## Implementation Notes

- Added immutable schema 16 recovery/performance acceptance evidence with workspace-safe transfer and backup preservation.
- Recovery evidence compares RPO `86400s` and RTO `14400s`; processing evidence compares draft p95 `300s` and fixed failure/retry alert thresholds while queue delay and manual-review remain report-only.
- The protected checklist now preserves blocked status precedence, exposes labelled local/provider evidence, and keeps live provider execution in deferred operator evidence.

## Spec Change Log

## Review Triage Log

| Reviewer | Finding | Disposition | Evidence / follow-up |
|---|---|---|---|
| Blind review | Provider signature was shape-checked but not cryptographically bound to a trusted key and payload. | Deferred | Recorded in `deferred-work.md`; the approved story boundary permits only a bounded provider envelope until the staging signing contract is approved. |
| Blind review | Caller-supplied local recovery measurements could be mistaken for a real recovery drill. | False positive for this bounded projection; operator-owned | The service labels evidence `deterministic_local`, stores no provider claim, and the runbook requires managed recovery evidence before pilot release. Provider-backed execution remains deferred. |
| Blind review | Caller-supplied local performance measurements could be mistaken for representative pilot load. | False positive for this bounded projection; operator-owned | Local evidence is explicitly labelled, cohort/sample context is retained, and missing local monitor data is incomplete rather than green. Live load remains deferred. |
| Blind review | Latest recovery fallback did not have readiness/failure-injection data. | Patched | Missing readiness is now fail-closed; failure injection is an explicit required field and an unpassed result blocks the gate. |
| Blind review | Failure-injection outcome was not represented. | Patched | Added bounded `passed`/`failed`/`not_run` validation and blocker projection. |
| Blind review | Queue/manual-review gaps could appear as successful report-only checks. | Patched | Report-only is emitted only when measured; unavailable values are incomplete. |
| Blind review | Scan status could default to an invented empty result. | Patched | Scan status is required and remains content-safe. |
| Blind review | Percentile ordering was not enforced. | Patched | Draft and queue p50/p95 measurements reject p50 greater than p95. |
| Blind review | Malformed route JSON could reach nested validators as null/list values. | Patched | Route input now requires an object before validation. |
| Blind review | Non-numeric rate percentages could raise uncaught runtime errors. | Patched | Rate validation rejects booleans, non-numeric, non-finite, and inconsistent supplied percentages. |
| Blind review | Transfer validation did not recompute stored comparison data. | Patched | Transfer validation recomputes normalized evidence, comparison, and fingerprint. |
| Blind review | Checklist validation did not revalidate persisted acceptance integrity. | Patched | Checklist now revalidates evidence and compares fingerprint, status, sources, owner, remediation, and correlation. |
| Blind review | Recovery acceptance ordering could select an in-progress row. | Patched | Recovery-drill fallback orders by newest immutable id. |
| Blind review | Missing optional rates were treated as malformed instead of unavailable. | Patched | Missing rates normalize to zero numerator/denominator with a null percent and produce incomplete target evidence. |
| Blind review | Duplicate recovery telemetry could be emitted. | Patched | The route emits one acceptance event with the complete safe field set. |
| Blind review | Recovery telemetry lacked comparison fields. | Patched | Telemetry includes status, evidence sources, correlation, targets/measurements, cohort, rates, owner, and remediation. |
| Edge-case review | Falsey recovery input could silently trigger database fallback. | Patched | Fallback occurs only when recovery is omitted (`None`). |
| Edge-case review | Concurrent acceptance inserts could fail or duplicate unexpectedly. | Patched | SQLite uses `INSERT OR IGNORE`; PostgreSQL uses a workspace-scoped conflict clause and the existing row is rechecked. |
| Edge-case review | Stored comparison and top-level correlation could be tampered with. | Patched | Checklist and transfer paths now recompute and compare all persisted integrity fields. |
| Edge-case review | Historical recovery selector was not carried through the HTML checklist path. | Patched | Route and workspace page preserve the selected recovery-performance acceptance. |
| Edge-case review | Surrogate text values could reach JSON/storage. | Patched | Safe text validation rejects Unicode surrogate code points. |
| Edge-case review | Unused actor argument could suggest an unbound audit identity. | False positive | Authorization context identity is the persisted actor boundary; the compatibility actor parameter is not used to override it. |
| Edge-case review | Scan counts are not reconciled to the draft cohort. | False positive for this story | Scan status is descriptive safe telemetry; scan policy/cohort semantics remain in the existing monitoring boundary. |
| Edge-case review | Workspace scope was not duplicated into every telemetry field. | False positive | Workspace authorization and scoped persistence are enforced at the service boundary; telemetry carries correlation and evidence labels without adding redundant tenant metadata. |
| Verification review | No end-to-end assertion covered recovery target blocker propagation. | Patched | Route test posts a target miss and asserts nested and top-level blocked status plus the safe blocker code. |
| Verification review | No fallback coverage existed for missing performance input. | Patched | Added local monitor fallback test and incomplete result assertion. |
| Verification review | No telemetry coverage existed for acceptance fields. | Patched | Route test captures the configured logger and asserts the safe acceptance event fields. |
| Verification review | No PostgreSQL transfer/immutability coverage existed for the new table. | Patched | Optional PostgreSQL integration now imports the acceptance row and asserts delete rejection when configured. |
| Verification review | No persisted-comparison tamper test existed. | Patched | Transfer test mutates the stored comparison and expects migration rejection. |

## Design Notes

The gate is a read-only projection over existing recovery and monitoring evidence. It may persist a bounded acceptance record when needed for historical release reports, but it must not duplicate backup restoration, readiness, worker, or metric calculation policy.

## Verification

**Commands:**
- `python3 -m unittest tests.test_backup tests.test_monitoring tests.test_pilot tests.test_runtime tests.test_review_delivery_e2e` -- expected: recovery, readiness, metrics, and checklist acceptance passes.
- `python3 -m unittest discover -s tests` -- expected: full suite passes with only configured optional integration skips.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 scripts/scan_leaks.py` -- expected: `LEAK_SCAN_OK`.
- `python3 scripts/verify_release.py` -- expected: `RELEASE_VERIFY_OK`.
- `git diff --check` -- expected: success.

**Manual checks (if no CLI):**
- Inspect the protected checklist for recovery/performance evidence source, targets, cohort sizes, blockers, owners, remediation, and correlation IDs; confirm no sensitive content or provider payloads appear.
