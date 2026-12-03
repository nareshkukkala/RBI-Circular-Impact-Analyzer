---
title: 'Complete remaining Phase 1 review acceptance'
type: 'feature'
created: '2026-12-03'
status: 'draft'
route: 'dispatch'
review_loop_iteration: 0
context:
  - /Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/backlog-acceptance.md
  - /Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/sprint-status.yaml
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Five Phase 1 stories remain in review even though their implementation and local tests are complete. Two can now be closed with newly collected evidence, while three require external data or systems that are not present in this workspace.

**Approach:** Record the live RBI registration and local revision/retention evidence, close only those stories whose acceptance is demonstrated, and prepare controlled evidence runs for pilot metrics and Jira. Never fabricate partner measurements, credentials, hosted retention policy, or external issue outcomes; leave those gates visibly blocked until authorized evidence exists.

## Boundaries & Constraints

**Always:** Preserve immutable source and revision history; keep direct Jira disabled until its validation gate passes; record only content-safe pilot telemetry; keep external prerequisites explicit and auditable; synchronize backlog and sprint status with evidence.

**Never:** Invent pilot or Jira results, use production credentials, delete workspace data, weaken TLS or allowlists, enable Jira writes without a validated HTTPS origin, or mark an externally dependent story done without its required evidence.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Live official registration | Approved RBI URL and trusted CA bundle | Source is stored with issuer, URL, hash and parse status | Publisher failure remains an explicit review blocker |
| Revision retention | Approved local retention policy and historical revisions | Prior snapshots remain readable within cutoff and protected work is held | Purge is dry-run/retryable and never removes referenced work |
| Missing pilot evidence | No de-identified matched cases or agreed benchmark | Scorecard remains incomplete with denominators and next action | Do not close Story 5.5 |
| Missing Jira environment | No sandbox, credentials or HTTPS origin | Mapping/dispatch remain disabled and safe CSV remains available | Do not attempt external writes |

</frozen-after-approval>

## Open Questions

- Pilot evidence — provide a de-identified matched pilot corpus and agreed benchmark, or keep Story 5.5 in Review with local scorecard capability only. The first closes measured pilot acceptance; the second avoids inventing partner results.
- Jira acceptance — provide an authorized HTTPS Jira sandbox, project and issue type, provider-injected credential reference/version, and workspace origin, or keep Stories 6.1 and 6.2 in Review. The first permits live preview/create/reconcile checks; the second preserves the disabled-by-default gate.
- Hosted retention — provide the approved customer retention/legal-hold schedule and reachable staging operator evidence, or treat local retention behavior as complete while retaining a separate operational release action. The first closes the hosted evidence gap; the second avoids inventing policy.

## Code Map

- `circular_app/sources.py` and `tests/test_intake.py` -- bounded official publisher intake, metadata/hash persistence and controlled failures.
- `circular_app/workflow.py`, `circular_app/retention.py`, `tests/test_review_delivery_e2e.py`, and `tests/test_retention.py` -- immutable revisions, audit visibility cutoff, retention holds, purge and retry behavior.
- `circular_app/pilot.py`, `tests/test_pilot.py`, and `circular_app/pilot_release.py` -- content-safe observations, scorecards, release checklist and measured targets.
- `circular_app/delivery.py`, `tests/test_jira_integration.py`, `tests/test_jira_mapping.py`, and `deployment/staging/RUNBOOK.md` -- disabled-by-default Jira validation, mapping, dispatch and reconciliation.
- `_bmad-output/implementation-artifacts/backlog-acceptance.md` and `sprint-status.yaml` -- evidence and story status synchronization.

## Tasks & Acceptance

**Execution:**
- [ ] Record live RBI registration and local revision/retention evidence, then close only substantiated statuses.
- [ ] Run the pilot scorecard against authorized de-identified cases when supplied; otherwise preserve Review with a precise blocker.
- [ ] Run Jira sandbox validation and one controlled create/reconcile exercise when supplied; otherwise preserve disabled state and Review.
- [ ] Run release validation, update evidence, commit, and push only verified changes.

**Acceptance Criteria:**
- Given an accessible official RBI publication, when the application imports it with trusted CA configuration, then issuer, URL, hash, parse status and metadata are persisted.
- Given approved historical revisions and a retention cutoff, when an audit reader requests them, then authorized history is visible and expired history is denied without mutation.
- Given pilot or Jira prerequisites are absent, when completion is assessed, then the tracker does not claim those external outcomes and records the exact next action.
- Given all required evidence is present, when the release gate runs, then the relevant stories are marked done and the repository remains clean.

## Implementation Notes

## Spec Change Log

## Review Triage Log

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: no errors.
- `git diff --check` -- expected: clean.
- `python3 scripts/verify_release.py` -- expected: `RELEASE_VERIFY_OK`.
