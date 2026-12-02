---
title: 'Monitor processing health and performance'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '8f4842329e82c328010e40818b5d5ee212a74ddb'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-4-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-4-3-keep-parser-and-model-processing-evidence-safe.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Durable processing records lifecycle state and safe identifiers, but operators cannot consistently see queue delay, stage/job duration, retry and manual-review rates, p50/p95 draft performance, or actionable threshold breaches. The pilot target of a first draft within five minutes at p95 for supported text circulars is therefore not measurable or operationally actionable.

**Approach:** Derive content-free processing measurements from durable job/source state and de-identified pilot observations; emit safe lifecycle telemetry with duration and queue-delay fields; evaluate bounded operational thresholds into structured alerts that identify severity, component, runbook, and correlation ID; and expose the resulting metrics through the approved operator surface.

**Approved decisions:** Extend the protected `/pilot` scorecard with processing metrics and structured alert details. Use documented fixed pilot defaults derived from the five-minute p95 target and safe reliability bands; thresholds are not workspace-configurable in this story.

## Boundaries & Constraints

**Always:** Use workspace-scoped authorization for metrics and alert history. Emit only bounded job/run/stage/correlation identifiers, timestamps, durations, queue delay, retry counts, outcomes, page counts, scan/manual-review classifications, and aggregate rates. Keep analyst/reviewer effort separate from elapsed assessment and job duration. Preserve UTC timing, retention behavior, and immutable job/audit history. Alerts must be deterministic, deduplicable, actionable, and linked to a runbook without document text, excerpts, prompts, credentials, request bodies, or raw provenance.

**Never:** Treat a metric as approval or dispatch authority; expose cross-workspace aggregates; log customer content; send external notifications without an explicit integration; silently repin sources; or claim the five-minute target is met without representative measurements.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| COMPLETED_JOB | Authorized workspace job with queued/started/completed timestamps and retries | Safe telemetry includes stage, queue delay, duration, outcome, retry count, and correlation ID | Missing or invalid timestamps yield bounded null measurements and a safe diagnostic |
| THRESHOLD_BREACH | Aggregate exceeds a configured/default failure, latency, retry, or stuck-work threshold | Structured alert includes severity, component, metric, observed value, threshold, runbook reference, and correlation ID | Invalid threshold/configuration is rejected; no alert contains content |
| PERFORMANCE_SAMPLE | Representative source/job set with page count, scan status, completion/manual-review outcome | Workspace-scoped summary records p50/p95 draft time, page count, scan status, retry rate, and manual-review rate | Empty or insufficient cohort reports unavailable rather than zero or a target claim |
| CROSS_WORKSPACE_QUERY | Caller lacks workspace access or requests another workspace's metrics | No data is disclosed and no aggregate is returned | Generic authorization denial |

</frozen-after-approval>

## Code Map

- `circular_app/telemetry.py` -- allowlisted redaction, safe routes, request duration; extend safe operational event fields and alert emission.
- `circular_app/jobs.py` -- durable lifecycle timestamps and `_telemetry`; derive queue delay/stage/job duration without changing job authority or retry behavior.
- `circular_app/pilot.py` -- workspace-scoped observation storage and scorecard; add p50/p95 and processing rate summaries using de-identified fields.
- `circular_app/workflow.py` -- existing assessment timing and review state; reuse only for measurement, never alter approval semantics.
- `circular_app/__main__.py` and `circular_app/workspace.py` -- protected operator presentation selected by Open Question 1.
- `deployment/staging/RUNBOOK.md` and `deployment/staging/template.json` -- alert thresholds, response links, safe metric evidence, and staging operational configuration.
- `tests/test_jobs.py`, `tests/test_pilot.py`, `tests/test_runtime.py`, and new monitoring tests -- lifecycle telemetry, aggregates, thresholds, authorization, redaction, and insufficient-cohort coverage.

## Tasks & Acceptance

**Execution:**
- [x] `circular_app/jobs.py` and `circular_app/telemetry.py` -- emit safe queue-delay/duration lifecycle measurements with retry/outcome/correlation fields -- make durable processing observable.
- [x] `circular_app/pilot.py` and monitoring support -- calculate p50/p95 draft time, page/scan cohort, retry rate, and manual-review rate -- measure the pilot target without content.
- [x] Monitoring/alert support and selected operator surface -- evaluate thresholds into deduplicable severity/component/runbook/correlation alerts -- make breaches actionable.
- [x] `deployment/staging/RUNBOOK.md` and `deployment/staging/template.json` -- document safe metric queries, thresholds, escalation, and retention -- support pilot operations.
- [x] Tests -- cover the matrix, redaction, workspace isolation, insufficient cohorts, threshold boundaries, and no-authority behavior -- prevent unsafe monitoring regressions.

**Acceptance Criteria:**
- Given a job or review workflow runs, when telemetry is emitted, then stage, duration, queue delay, outcome, retries, and safe correlation identifiers are recorded without content or credentials.
- Given a component exceeds a threshold, when monitoring evaluates it, then an actionable alert identifies severity, component, runbook, and correlation ID without external side effects.
- Given representative sources are processed, when performance is measured, then p50/p95 draft time, page count, scan status, retry rate, and manual-review rate are recorded with insufficient cohorts explicitly unavailable.
- Given a caller lacks workspace access, when metrics or alerts are requested, then no cross-workspace data is disclosed.

## Implementation Notes

- Added content-free lifecycle measurements, workspace-scoped processing metrics, fixed pilot thresholds, deterministic alert persistence, and protected `/pilot` scorecard presentation.
- Added schema/backup/transfer preservation for alert history plus staging runbook and manifest documentation.
- Added monitoring tests covering safe telemetry, invalid timestamps, p50/p95 cohorts, insufficient measurements, threshold validation, alert deduplication, and workspace isolation.

## Review Triage Log

- Patched (medium): the scorecard now returns p50/p95 queue-delay, job-duration, and stage-duration aggregates.
- Patched (medium): running jobs are only classified as stuck after the documented age threshold.
- Patched (medium): retry rate now uses all jobs and includes child retry runs, preventing rates above 100% and missed new-run retries.
- Patched (medium): the pilot summary now marks p50/p95 and target status unavailable for cohorts smaller than two.
- Patched (medium): processing-alert history is purged by the workspace default retention schedule.
- Patched (medium): transfer validation now rejects invalid timestamps, booleans, NaN, and infinity in alert records.
- Patched (low): critical stuck alerts now store the 1,800-second critical threshold rather than the warning threshold.
- Patched (low): top-level status stage duration now follows the job's current stage rather than the first stage.
- Patched (medium): alert history now exposes whether each retained alert is active in the current evaluation.
- Patched (medium): terminal jobs and completed stages with missing timing fields now emit bounded missing-timestamp diagnostics.
- Patched (medium): lifecycle telemetry fills omitted retry, run, stage, and correlation fields from the durable job row.
- Patched (medium, carried): retry-rate calculation is corrected for nonterminal and child retry jobs.
- Patched (medium, carried): insufficient pilot cohorts no longer claim p50/p95 target performance.
- Patched (medium): malformed persisted page counts are ignored as unavailable rather than crashing the protected scorecard.
- Patched (medium, carried): transfer alert timestamps are validated before import.
- Patched (medium): tests now cover failure/retry alerts, stuck warning/critical boundaries, and inclusive threshold behavior.
- Patched (medium): backup and transfer tests now assert alert history fields and occurrences survive round trips.

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass, including monitoring, telemetry, jobs, pilot, runtime, and authorization coverage.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- expected: valid manifest.
- `git diff --check` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: release verification succeeds.

**Manual checks (if no CLI):**
- Confirm alert and metric evidence contains only safe identifiers and links to the documented runbook; confirm the five-minute target is labeled as measured/proposed rather than guaranteed.
