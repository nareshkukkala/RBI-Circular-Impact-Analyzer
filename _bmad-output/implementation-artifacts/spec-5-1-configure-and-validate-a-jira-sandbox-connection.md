---
title: 'Configure and validate a Jira sandbox connection'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '5aca0580ff350ab3f2c091a3c650efe2acb1f2e5'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-5-context.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Jira handoff currently relies on environment configuration and can proceed without a persisted, workspace-scoped record that the target, issue type, credential version, and required permissions were validated. Operators therefore cannot safely distinguish a configured sandbox from an unavailable, unauthorized, or stale destination before later mapping and dispatch work.

**Approach:** Add a protected workspace settings surface and immutable integration revisions that store only normalized target metadata, an opaque secret reference, credential version, validation evidence, and enablement state. Validate the target through bounded read-only Jira calls, retain safe diagnostics and audit history, and require a successful current validation before enablement; never perform issue creation during configuration or validation.

**Approved decisions:** Only workspace-wide Product administrators may configure or validate the integration. Sandbox targets must be present in an explicit environment-provided HTTPS Atlassian allowlist. Configuration persists only an opaque secret reference matched to provider-injected credentials and credential version; local raw credential entry is out of scope.

## Boundaries & Constraints

**Always:** Scope configuration and status to the authorized workspace. Preserve immutable revisions and audit events for save, validation, enable, disable, and failure outcomes. Store and display only the HTTPS Atlassian site, project and issue-type identifiers, opaque secret reference, credential version, UTC validation time, safe permission diagnostics, and state. Resolve secret values only through the approved server-side provider contract. Validate site availability, project identity, issue-type availability, and the minimum create/browse permissions with bounded response handling. Keep enablement disabled until validation succeeds for the current revision, and invalidate enablement when target or credential metadata changes.

**Never:** Persist or echo secret values, authorization headers, raw provider responses, document content, request bodies, or credentials; create, edit, or delete Jira issues during validation; allow cross-workspace reads or writes; enable an unapproved/unavailable/under-permissioned target; silently reuse a prior validation after material configuration or access changes; or make configuration authority for assessment approval or dispatch.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| SAVE_CONFIGURATION | Authorized manager supplies site, project, issue type, secret reference | New disabled integration revision is stored without secret value and with validation state `unvalidated` | Invalid target, identifiers, or reference is rejected with safe field diagnostics |
| VALIDATE_SUCCESS | Current disabled revision and provider-injected credential version; Jira target answers required read-only checks | Validation records canonical project/issue-type IDs, permissions, UTC time, credential version, safe success outcome; no issue-create request occurs | Malformed bounded response fails closed |
| VALIDATE_FAILURE | Target unavailable, unapproved, unauthorized, missing permission, or issue type unavailable | Revision remains disabled with typed safe diagnostics and prior history preserved | No external write; no raw response or credential disclosure |
| ENABLE_STATUS | Validated current revision is enabled or viewed by an authorized manager | Enablement is allowed only after current success; status shows target, credential version, validation time, diagnostics, and state | Stale/unvalidated revision cannot enable; unauthorized caller gets generic denial |
| CROSS_WORKSPACE_QUERY | Caller has no access to the integration workspace | No configuration, status, diagnostics, or secret reference is disclosed | Generic authorization denial |

</frozen-after-approval>

## Code Map

- `circular_app/delivery.py` -- reuse `JiraConfig`, bounded HTTPS transport, Atlassian host validation, and add read-only target/permission validation without issue creation.
- `circular_app/secrets.py` and `circular_app/config.py` -- reuse managed-secret contract and version validation; never persist resolved values.
- `circular_app/migrations/__init__.py`, `migrations/transfer.py`, and `backup.py` -- add workspace-owned immutable integration revisions/audit records and preserve only safe metadata through transfer/restore.
- `circular_app/authorization.py`, `circular_app/__main__.py`, and `circular_app/workspace.py` -- protect `/settings/jira` with workspace and role checks, CSRF, safe status rendering, and no raw provider payloads.
- `circular_app/telemetry.py` and `deployment/staging/RUNBOOK.md` -- emit bounded save/validation outcomes and document operator diagnostics without secrets.
- `tests/test_delivery.py`, `tests/test_review_delivery_e2e.py`, `tests/test_migrations.py`, `tests/test_jobs.py`, and `tests/test_isolation.py` -- cover validation transport, route authorization, persistence, transfer/backup, workspace isolation, and no-write guarantees.

## Tasks & Acceptance

**Execution:**
- [x] `circular_app/delivery.py` -- add safe read-only target/project/issue-type/permission validation and typed diagnostics -- detect configuration problems before issue creation.
- [x] `circular_app/migrations/__init__.py`, `migrations/transfer.py`, and `backup.py` -- persist immutable workspace-scoped integration revisions and audit history without secret values -- preserve configuration evidence safely.
- [x] `circular_app/__main__.py` and `circular_app/workspace.py` -- add protected save/validate/enable/disable/status settings flow -- give authorized operators a safe control surface.
- [x] `circular_app/telemetry.py` and staging documentation -- record safe integration outcomes and operator response guidance -- support production operations without leakage.
- [x] Tests -- cover the matrix, permissions, no-write validation, secret non-persistence, stale enablement, transfer/backup, and workspace isolation -- prevent unsafe handoff regressions.

**Acceptance Criteria:**
- Given an authorized operator supplies a site, project, issue type, and secret reference, when configuration is saved, then a disabled revision is persisted without the secret value.
- Given a current configuration, when validation runs, then target availability, canonical project/issue type, and required permissions are checked through read-only calls and safe evidence is recorded without an issue-creation request.
- Given the target is unapproved, unavailable, or missing permissions, when validation runs, then it remains disabled with safe actionable diagnostics and prior history is preserved.
- Given validation succeeds, when status is viewed, then target metadata, credential version, validation time, diagnostics, and enablement state are shown without secrets.
- Given a caller lacks workspace or configuration authority, when configuration or status is requested, then no cross-workspace data is disclosed and no state changes.

## Implementation Notes

- Implemented immutable SQLite/PostgreSQL revision and audit records with database-level update/delete guards.
- Added a Product-admin-only `/settings/jira` flow with CSRF protection, explicit sandbox allowlist enforcement, provider-injected credential resolution, safe diagnostics, and disabled-by-default lifecycle transitions.
- Jira validation is bounded to read-only project, issue-type, identity, and permission calls; provider transport/configuration failures fail closed without exposing provider details.
- Transfer, backup, telemetry, staging guidance, and tests cover secret non-persistence, workspace isolation, stale credentials, failure diagnostics, no-write validation, and immutable history.

## Spec Change Log

## Review Triage Log

| Finding | Verdict | Evidence and disposition |
|---|---|---|
| Missing invalid-CSRF mutation coverage | low | The route already compared the token correctly, but the test could not detect a bypass. Added an invalid-token request and asserted no revision was created; patched verification. |
| Missing HTTP coverage for validate/enable/disable | medium | Direct service coverage did not protect route dispatch. Added route assertions for failed validation, blocked enablement, and disablement; patched verification. |
| Missing OIDC Product-admin settings coverage | medium | The authorization predicate was correct but unverified at the HTTP boundary. Added a workspace-wide OIDC Product-member test; patched verification. |
| Missing PostgreSQL Jira lifecycle coverage | medium | SQLite tests and SQL text checks did not exercise the PostgreSQL service path. Added a live-PostgreSQL Jira save/audit test; it skips safely when no test URL is configured. |
| Staging manifest lacked Jira provider bindings | medium | The new settings validation contract could not receive its allowlist, opaque reference, credential version, or provider credential in staging. Added references, environment bindings, IAM access, validator expectations, and runbook parameters. |
| Dispatch still reads legacy environment configuration | false | The frozen intent explicitly says this story must not become assessment approval or dispatch authority; dispatch integration is reserved for later Epic 5 stories. |
| Enable did not re-check the sandbox allowlist | high | Removing approval after validation could still allow enablement. Added allowlist checks and immutable failure evidence before enablement. |
| Validation could mix a result with a newer revision | high | A concurrent save could attach old provider evidence to new metadata. Added revision comparison under an immediate write lock and fail-closed stale evidence. |
| Enable could mark a newer unvalidated revision enabled | high | A concurrent save could bypass the initial valid-row check. Added checked-revision/state validation under an immediate write lock and stale failure evidence. |
| Revision allocation was not serialized | medium | Concurrent lifecycle writes could collide on the workspace revision unique key. Added immediate/advisory write locking to all mutating lifecycle paths. |
| Malformed Jira transfer rows could raise raw mapping errors | medium | Jira-specific validation indexed rows before shape validation. Added explicit row-shape checks and safe MigrationError handling. |
| Audit actor could be caller-spoofed | medium | The API accepted an alternate actor reference. Audit attribution is now always bound to the authenticated context identity. |
| Invalid-save/blocked-enable audit gap | false | Blocked enablement now creates immutable failure evidence. An invalid save has no valid revision to attach and is rejected with safe diagnostics/telemetry before persistence, as required by the matrix. |
| Credential version was not bounded to the managed-secret contract | medium | Added the shared managed-secret version grammar and length bound before persistence or enablement. |
| Provider IDs and names were not bounded before persistence | medium | Added safe provider identifier and issue-type validation before writing canonical metadata. |
| Permission diagnostics were not visible in settings | low | Safe permission names were already persisted but dropped from rendering. The settings view now displays only the bounded permission list. |
| Issue-type validation stopped at the first 100 results | medium | Added bounded pagination (maximum ten pages) for Jira create metadata. |
| Project response key could differ from the configured project | high | Validation could authorize the wrong project. It now requires the canonical provider key to match the configured key. |
| Transfer could resurrect failed/unvalidated enablement | high | Added an import invariant requiring `enabled=1` only with `validation_state=valid`. |
| PostgreSQL Jira sequences were not reset after transfer | medium | Added both Jira tables to the sequence reset list. |
| OIDC authority revocation could escape the Jira route | high | The settings route now converts request-time authorization loss into the same generic 404 denial used elsewhere. |

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass, including Jira transport, configuration, migration, isolation, and route coverage.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- expected: valid manifest.
- `git diff --check` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: release verification succeeds.

**Manual checks (if no CLI):**
- Confirm the settings page and audit/telemetry evidence contain only safe target metadata and opaque references; confirm validation never sends `/rest/api/3/issue` and never enables a failed target.
