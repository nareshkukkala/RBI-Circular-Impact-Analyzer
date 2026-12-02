---
title: 'Reconcile uncertain Jira outcomes safely'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: 'fb0fdc59c6530e2cfa7fc58d96c3e4c960fd8126'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-5-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-5-3-dispatch-approved-stories-idempotently.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 5.3 safely holds ambiguous Jira writes, but durable uncertain and outcome-less attempts cannot yet be reconciled; the existing route only understands legacy assessment history and can neither preserve provider evidence nor resolve a crashed claim.

**Approach:** Add a workspace-scoped reconciliation service and operator surface that reads the original immutable intent, queries Jira using the pinned target and marker, and records an immutable evidence/decision trail. A unique verified issue confirms success; inconclusive evidence remains held; a separately authorized disposition may resolve a definite failure, without ever performing an automatic create or retry.

**Approved decisions:** Reconciliation is lookup-only and uses the original pinned target/marker; empty, ambiguous, paginated, or mismatched provider evidence remains uncertain; every resolution or hold is append-only, workspace-scoped, and safe for later retry/review. Workspace-wide Product users retain reconciliation authority; manual disposition can confirm a hold but cannot declare failure; an outcome-less claim becomes reconciliation-required after 15 minutes; retargeting requires resolving or abandoning the old intent first; and only a typed provider rejection or verified operator disposition can establish definite failure.

## Boundaries & Constraints

**Always:** Require current workspace authorization, preserve the original intent and attempt pins, verify provider evidence against the pinned site/project/marker, persist bounded secret-free evidence and actor/request identity, keep changed revisions/access on hold until explicit disposition, and make repeated reconciliation idempotent.

**Never:** Create or automatically retry a Jira issue during reconciliation; accept an operator-supplied issue key as proof; treat an empty search as proof of absence; overwrite immutable intent/outcome history; persist provider responses, credentials, or document excerpts; or cross workspace/target boundaries.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| UNIQUE_MATCH | Uncertain or stale in-flight attempt; one exact marker match on pinned target | Record confirmed success, safe issue reference, evidence code, and audit event | No create/retry; mismatched project/marker stays held |
| NO_UNIQUE_MATCH | Empty, paginated, duplicate, unavailable, or malformed lookup result | Preserve uncertain/held state with bounded evidence and next action | No retry; provider failure is not proof of absence |
| DEFINITE_FAILURE | Provider evidence or authorized disposition establishes no issue was created | Record definite failure and make only that row eligible for a later explicit retry | Require authorization and immutable rationale |
| CHANGED_PINS | Target, mapping, approval, story, assessment, or access changed after claim | Keep the original intent held and require explicit disposition | No provider write; stale evidence is not enough |
| REPEAT_RECONCILIATION | Same intent/attempt and request repeated | Reuse the existing resolution/evidence without duplicate lookup decision rows | Reject conflicting request identity |

</frozen-after-approval>

## Code Map

- `circular_app/delivery.py` -- reuse `JiraClient.lookup`, `JiraOutcome`, pinned `JiraDispatchService` state checks, and immutable outcome recording; add lookup evidence and reconciliation decisions without changing create semantics.
- `circular_app/migrations/__init__.py`, `migrations/transfer.py`, and `backup.py` -- extend immutable, workspace-owned evidence/decision storage and preserve it through transfer and restore without provider content.
- `circular_app/workflow.py`, `__main__.py`, and `workspace.py` -- replace the legacy story-only reconcile action with intent/attempt commands, authorization, CSRF-protected controls, safe statuses, and assessment handoff projection.
- `circular_app/telemetry.py` -- emit only bounded intent/attempt IDs, resolution status, safe codes, and counts.
- `tests/test_jira_mapping.py`, `tests/test_delivery.py`, `tests/test_workflow.py`, `tests/test_review_delivery_e2e.py`, `tests/test_migrations.py`, and backup/transfer tests -- cover lookup evidence, stale claims, operator decisions, authorization, idempotency, no-create behavior, and recovery.

## Tasks & Acceptance

**Execution:**
- [x] `circular_app/delivery.py` -- implement pinned lookup reconciliation and explicit resolution commands -- prevent duplicate writes while recovering uncertain claims.
- [x] `circular_app/migrations/__init__.py`, `migrations/transfer.py`, and `backup.py` -- persist immutable bounded reconciliation evidence and decisions -- retain auditability and workspace isolation.
- [x] `circular_app/workflow.py`, `__main__.py`, and `workspace.py` -- expose authorized intent-based reconciliation and safe handoff statuses -- remove the legacy durable-outcome gap.
- [x] `circular_app/telemetry.py` -- add redaction-safe reconciliation events -- avoid provider/document leakage.
- [x] Tests -- cover unique match, no match, ambiguity, in-flight recovery, stale pins, operator disposition, idempotency, transfer, backup, and no external create -- protect the retry boundary.

**Acceptance Criteria:**
- Given an uncertain or reconciliation-required attempt, when the authorized service checks Jira, then it uses the pinned target and marker and records a verified unique match as success without creating an issue.
- Given lookup evidence is empty, ambiguous, paginated, unavailable, or mismatched, when reconciliation runs, then the intent remains held/uncertain with bounded evidence and no retry.
- Given definite failure is established by the selected evidence/disposition policy, when an authorized operator resolves it, then the decision and rationale are immutable and only that story becomes eligible for a later explicit dispatch.
- Given any approval, mapping, target, story, assessment, or access pin changed, when reconciliation is requested, then no write or retry is permitted until the selected explicit disposition is recorded.
- Given reconciliation is repeated with the same request identity, when it runs, then the existing resolution is reused and no duplicate provider write or audit decision is created.

## Implementation Notes

- Schema version 13 adds immutable workspace-scoped reconciliation evidence and operator decision records, with transfer and backup validation.
- Reconciliation uses the original intent target/project/issue type/marker, refuses lookup before 15 minutes for outcome-less claims, and never calls Jira create.
- Unique verified matches become durable success evidence and are reused by later dispatch requests; no-match, ambiguous, unavailable, malformed, and changed-pin cases remain held.
- Product authorization is rechecked at reconciliation time. Operator decisions are limited to hold or abandon with bounded rationale; abandon is required before a changed target can create a new intent.
- The assessment surface now lists durable intent states and posts reconciliation by intent ID; telemetry emits only bounded IDs and safe resolution codes.

## Spec Change Log

## Review Triage Log

- `high / patch` — The durable-intent UI defaulted every reconciliation submission to `hold`, preventing lookup-only reconciliation. Added a separate lookup form and explicit hold/abandon disposition form.
- `high / patch` — Provider lookup accepted a key without defense-in-depth marker/project/issue-type verification. Lookup now requests and validates bounded issue identity fields before confirming success.
- `high / patch` — Injected lookup clients without a pinned configuration could return evidence for another target. Reconciliation now requires matching site, project, and issue type, or records a safe held result.
- `high / patch` — Durable UI projection preferred the uncertain dispatch outcome and rendered all attempts. It now projects the latest attempt per intent and prefers the latest reconciliation evidence and issue reference.
- `high / patch` — Terminal attempts could receive contradictory operator decisions. Terminal succeeded/failed attempts now reject new dispositions.
- `high / patch` — Reused request IDs did not compare incoming decisions/rationales and young-claim responses lost their original timing resolution. Conflicts now fail closed and evidence-code resolution is reused.
- `high / patch` — Provider/evidence codes and rationale lacked bounded safety validation. Codes are constrained to safe identifiers and rationale rejects control/restricted-content patterns.
- `high / patch` — Typed provider rejection from lookup was held as merely uncertain. It now records confirmed failure; local configuration failures remain distinguishable.
- `high / patch` — Reconciliation routes could be invoked against an intent through a different assessment URL. The route now checks the intent’s pinned assessment.
- `high / patch` — Transfer validation did not bind recovered issue keys/URLs to the pinned project/site or to each other. Semantic checks now enforce those relationships.
- `medium / patch` — Abandoning a changed non-target pin could collide with the immutable intent uniqueness boundary. Abandon is now accepted for retargeting only when the target revision changed, matching the frozen intent.
- `medium / patch` — Authorization regression coverage was absent. Added Product-only and cross-workspace rejection tests with no lookup calls.
- `medium / patch` — Target and assessment pin-drift paths were untested. Added no-lookup held-state tests; story/approval drift is preceded by the immutable assessment-revision drift guard.
- `medium / patch` — Abandon-before-retarget behavior was untested. Added a new-target intent and explicit-dispatch test.
- `medium / patch` — Backup/restore decision preservation was untested. Added evidence/decision rows and manifest/restore assertions.
- `false` — The claimed missing lookup client target guard is now present and exercised through the matching-config test client; unconfigured clients are rejected.
- `false` — The claimed issue-type and issue-reference integrity gaps are addressed by provider-field verification and transfer semantic validation.

## Design Notes

Reconciliation is a separate lookup/decision state machine from creation. Provider evidence is derived from the original intent's pinned target and marker; current configuration can block new work but cannot rewrite what the original attempt meant.

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass, including durable reconciliation and no-create coverage.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- expected: valid manifest.
- `git diff --check` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: release verification succeeds.

**Manual checks (if no CLI):**
- Confirm uncertain reconciliation never calls the Jira create endpoint, provider evidence is bounded, and a changed target or access state cannot authorize retry.
