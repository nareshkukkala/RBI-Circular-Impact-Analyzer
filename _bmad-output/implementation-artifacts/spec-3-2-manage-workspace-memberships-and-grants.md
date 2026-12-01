---
title: 'Manage workspace memberships and grants'
type: 'feature'
created: '2026-12-01'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '8437c118524247ec97418802ec190ead2c267338'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-3-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-3-1-authenticate-users-through-hosted-identity.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/platform-contract-phase2.md'

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 3.1 verifies a Cognito identity but still resolves authorization from startup-loaded named-account JSON. There is no durable membership record, activation state, grant history, or administrative workflow, so access cannot be changed safely without redeploying credentials and cannot provide auditable ownership of those changes.

**Approach:** Add a workspace-owned membership model and an administrative Workspace Settings surface that manages role, entity grants, activation, and audit metadata for verified identities. Resolve active membership on each protected request so deactivation and grant changes take effect immediately, while preserving Story 3.1 token verification and the existing role/action authorization rules.

**Decisions:** Administrators map pre-created Cognito identities only; the pilot keeps one active workspace per deployment while storing workspace-keyed membership rows and deferring explicit workspace selection to Story 3.3; entity grants remain exact case-sensitive catalog names with `null` representing workspace-wide access.

## Boundaries & Constraints

**Always:** Store workspace, stable identity reference, issuer, role, exact grant scope, active state, created/updated timestamps, actor, and reason; require an authenticated authorized administrator for mutations; make membership reads and mutations generic across unauthorized workspaces; preserve immutable membership history; recheck active membership before protected actions; emit only safe identity/reference, outcome, request ID, timestamp, and membership IDs in telemetry.

**Never:** Store bearer tokens or passwords in membership rows, overwrite history, allow self-escalation, infer authorization from client-supplied role/entity fields, expose whether an unauthorized identity or workspace exists, change Story 3.1 signature/revocation behavior, or claim live Cognito/MFA/provider evidence from local tests.

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|----------------------------|----------------|
| ADD_MEMBER | Authorized administrator, verified identity, supported role, valid grants | Active membership is created with issuer, actor, reason, timestamps, and audit event | Duplicate active membership or invalid grant fails without mutation |
| UPDATE_GRANTS | Existing active membership and new role/grants | New immutable membership version becomes effective on the next request | Unauthorized actor, unsupported role, or unknown entity fails generically |
| DEACTIVATE | Active membership and administrator reason | Membership becomes inactive; later protected requests deny without resource disclosure | Repeated deactivation is idempotent and audited once per change |
| REACTIVATE | Inactive membership and administrator reason | A new active version is created and access resumes on the next authorization check | Reactivation cannot bypass current workspace or grant validation |
| UNASSIGNED_IDENTITY | Valid Cognito token without an active membership | No account/workspace context is created and protected access is denied generically | Authentication telemetry contains no token, claims, or resource details |

</frozen-after-approval>

## Code Map

- `circular_app/access.py` -- current `Account`, `permits()`, named-account loading, and hosted identity mapping; preserve role semantics while adding membership resolution/validation beside the static development path.
- `circular_app/__main__.py` -- request auth gate, current role/entity filtering, Workspace Settings routes, generic denial behavior, and safe telemetry integration.
- `circular_app/migrations/__init__.py` and `circular_app/migrations/transfer.py` -- add a versioned membership/history schema and include workspace-owned membership rows in snapshots/backups without editing migrations 1–4.
- `circular_app/sources.py` / `circular_app/database.py` -- reuse Store/Postgres connection and workspace identity boundaries; do not redesign data adapters.
- `circular_app/workflow.py`, `catalog.py`, and `pilot.py` -- reuse existing role/action checks; pass resolved membership context into callers without changing domain ownership.
- `tests/test_migrations.py`, `tests/test_identity.py`, `tests/test_runtime.py`, `tests/test_review_delivery_e2e.py`, and new membership tests -- cover schema upgrade, mutation audit, generic denial, immediate effect, role/grant behavior, and local compatibility.

## Tasks & Acceptance

**Execution:**
- [x] Add a new transactional membership/history migration and transfer/backup coverage.
- [x] Implement workspace-scoped membership resolution, validation, activation/deactivation, and immutable audit records.
- [x] Add authorized Workspace Settings operations for add, update, deactivate, and reactivate with generic denial responses.
- [x] Integrate active membership into request authorization without changing Story 3.1 token verification or existing domain action rules.
- [x] Add tests for all matrix scenarios, role/entity boundaries, duplicate/conflicting mappings, immediate revocation, and migration compatibility.
- [x] Document operator/provider boundaries and the membership evidence required before pilot data admission.

**Acceptance Criteria:**
- Given an authenticated administrator, when a membership is created or changed, then workspace, identity, issuer, role, grants, activation state, actor, reason, timestamps, and immutable history are recorded.
- Given an identity with no active membership or a deactivated membership, when a protected resource is requested, then access is denied generically without revealing workspace or resource existence.
- Given a membership grant changes, when the same identity makes a subsequent request, then the new role/entity scope is used without process restart.
- Given an unauthorized identity or cross-workspace mutation attempt, when membership administration is requested, then no row or audit state changes and the response is generic.
- Given the existing local development mode, when tests and loopback workflows run, then Story 3.1 local Basic authentication and current role behavior remain functional.

## Implementation Notes

- Added schema version 5 for workspace membership versions and append-only audit events; membership rows retain the full grant/activation state for each version and resolve only the latest version at request time.
- Hosted authentication still verifies Story 3.1 tokens first. Existing named-account mappings bootstrap compatible membership rows once; subsequent authorization uses durable membership state, so new assignments do not require a restart.
- Workspace-wide Compliance and Product memberships administer pre-created Cognito identities through `/settings/memberships`; invalid, unauthorized, cross-workspace, and self-escalating mutations return generic denials.
- Membership rows and audit events participate in SQLite/PostgreSQL transfer and backup/restore validation. Cognito invitation lifecycle, MFA, live tenant evidence, and shared revocation remain operator/provider-owned.

## Spec Change Log

- 2026-12-01: Implemented schema v5, request-time membership authorization, Workspace Settings administration, transfer/backup coverage, tests, and operator documentation.

## Review Triage Log

- `patch` — PostgreSQL membership migration initially left `updated_at` as `TEXT`; the PostgreSQL DDL now converts it to `TIMESTAMPTZ`, with SQL-generation coverage.
- `patch` — Reviewer assignment still used startup accounts; hosted submissions now resolve active Compliance memberships, while local Basic mode keeps the existing account path.
- `patch` — Deactivate/reactivate accepted stale historical IDs and could mutate the latest state; both operations now require the current membership version.
- `patch` — Snapshot import accepted malformed membership grants/history metadata; transfer validation now checks identity references, roles, versions, predecessor links, grants, audit linkage, and workspace ownership.
- `patch` — Direct SQL could rewrite membership history; SQLite triggers and PostgreSQL triggers now reject updates/deletes on membership and audit history.
- `patch` — Membership telemetry omitted action and membership ID; safe fields and successful/denied event emission now include them without claims or credentials.
- `patch` — Membership-derived entity scope and HTTP update/reactivation lacked coverage; tests now exercise restricted visibility, generic settings denial, update, deactivate, reactivate, and next-request behavior.
- `patch` — Cross-workspace/unauthorized behavior was under-tested; the hosted settings test verifies an unauthorized member receives a generic `404`, and store operations remain workspace-bound.
- `patch` — PostgreSQL membership behavior was unverified; the optional live PostgreSQL integration now covers add, resolve, update, deactivate, and reactivate when `RBI_TEST_POSTGRES_URL` is configured.
- `patch` — Backup/transfer fixtures covered only one membership version; fixtures now round-trip four immutable versions and four audit events.
- `patch` — Audit metadata assertions were incomplete; tests now assert version linkage, workspace, issuer, request IDs, reasons, timestamps, and predecessor linkage.
- `patch` — Existing schema-v4 upgrade coverage was absent; migration tests now apply migration 5 to a database with recorded versions 1–4 and verify readiness/indexes.
- `patch` — Audit history rendering was unbounded; audit queries now cap the settings view at the latest 200 events (with a hard maximum of 1000).
- Review-layer availability — the edge-case hunter could not read its instruction snapshot in the isolated reviewer workspace and returned the exact missing-path failure; no edge findings were produced by that layer.

## Design Notes

- **Intent gaps:** live Cognito invitation lifecycle, explicit multi-workspace selection, and stable entity-ID migration remain outside this story; role capabilities and immediate next-request effect are settled by existing code and epic constraints.
- **Irreversibles:** schema migration, immutable membership/audit history, and access mutations alter durable authorization state; no external Cognito invitation or live deployment action is performed locally.
- **Footprint:** expected changes span migrations/transfer, access/request authorization, Workspace Settings UI, tests, and operator documentation; Story 3.1 identity verification remains a dependency, not a rewrite target.

## Verification

**Commands:**
- `python3 -m unittest tests.test_memberships tests.test_migrations tests.test_identity tests.test_runtime` -- membership and compatibility tests pass.
- `python3 -m unittest discover -s tests` -- full regression suite passes.
- `python3 -m compileall -q circular_app deployment scripts tests` -- no syntax errors.
- `python3 scripts/verify_release.py` -- release contracts remain valid.
- `git diff --check` -- no whitespace errors.
