---
title: 'Complete security, isolation, and audit acceptance'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '3921960069b4acf2b4779cb1cc9b359090ba7eb0'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-6-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-3-3-enforce-isolation-across-application-and-background-access.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-3-4-manage-secrets-and-credential-rotation.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-6-1-validate-representative-regulatory-scenarios.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Epics 3–5 provide authorization, tenant isolation, safe artifacts, durable jobs, managed secrets, and audit projections, but the pilot gate does not yet prove those controls together against representative identities and hostile scope changes. A release could therefore pass scenario validation while an access, disclosure, or evidence-integrity risk remains untested.

**Approach:** Add a versioned, workspace-scoped security acceptance manifest and append-only test results, covering authentication, grants, links, objects, exports, jobs, secrets, cross-tenant boundaries, and denial/audit behavior. Project the aggregate into the existing protected release checklist; mandatory failures remain blockers and provider-backed staging evidence is explicitly distinguished from deterministic local evidence.

## Boundaries & Constraints

**Always:** Reuse the existing authorization and service boundaries; test both positive authorized paths and unauthorized, revoked, stale, forged-scope, cross-workspace, and cross-entity paths. Record only bounded test identifiers, control codes, outcome, correlation/request ID, actor/workspace scope, timestamp, and safe remediation metadata. A denied action must not expose protected content and must leave safe audit evidence. Pin manifest versions and test inputs; preserve append-only history and workspace isolation. Keep the aggregate fail-closed until every mandatory control has a passing result and required evidence source.

**Never:** Treat local fixtures as live OIDC, AWS, object-store, queue, secret-provider, or external-integration proof; persist credentials, tokens, document text, request bodies, or denial payloads; bypass current-membership revalidation; mutate production or external Jira from an acceptance run; or create release exceptions in this story if Story 6.4 owns final authorization.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| AUTHORIZED_CONTROL | Representative identity, role, entity, workspace, artifact/job/export, and pinned revision | The permitted operation succeeds and records a bounded passing result | Missing pin or current membership fails closed |
| DENIED_OR_REVOKED | Wrong role/entity/workspace, revoked membership, stale job envelope, forged key, or expired scope | Operation is denied generically; no protected value is returned; safe denial/audit evidence is associated with the test | Unexpected success is a mandatory blocker |
| SECRET_OR_LEAK_CONTROL | Missing/wrong-environment/revoked secret or synthetic leak marker in a selected surface | Consumer/scan fails closed without echoing the value | Leak or unsafe error blocks the release |
| INCOMPLETE_OR_REPEAT | Missing mandatory result, provider evidence not supplied, or repeated manifest with changed inputs | Checklist stays blocked/incomplete; identical repeat is idempotent and conflicting repeat is rejected | No result may be upgraded silently |

</frozen-after-approval>

## Code Map

- `circular_app/authorization.py:14-250`, `circular_app/memberships.py:77-262`, and `circular_app/identity.py:108-301` -- current generic denials, membership/entity revalidation, revocation, and safe denial evidence; preserve these contracts while driving the acceptance matrix.
- `circular_app/artifacts.py:321-370`, `circular_app/workflow.py:51-115,950-985`, and `circular_app/delivery.py:815-1145,1411-1435` -- scoped object, revision, export, and handoff boundaries to exercise without adding bypasses.
- `circular_app/jobs.py:171-380`, `circular_app/worker.py:28-69`, `circular_app/secrets.py:72-145`, and `circular_app/leak_scan.py` -- background reauthorization, safe job audit/telemetry, managed-secret failures, and leak scanning.
- `circular_app/scenarios.py:204-588`, `circular_app/workspace.py:546-573`, and `circular_app/__main__.py:669-706` -- immutable release evidence pattern and existing protected checklist surface to extend with security status/blockers.
- `circular_app/migrations/*`, `circular_app/backup.py`, and `circular_app/migrations/transfer.py` -- schema, backup, and selected-workspace transfer preservation for any new append-only acceptance records.
- `tests/test_isolation.py`, `tests/test_identity.py`, `tests/test_artifacts.py`, `tests/test_jobs.py`, `tests/test_worker.py`, `tests/test_secrets.py`, `tests/test_runtime.py`, `tests/test_review_delivery_e2e.py`, and `tests/test_scenarios.py` -- existing positive/negative evidence and checklist regression coverage.
- `scripts/verify_release.py`, `scripts/scan_leaks.py`, `deployment/staging/RUNBOOK.md`, and `.github/workflows/ci.yml` -- deterministic release gate and operator/provider evidence boundaries.

## Tasks & Acceptance

**Execution:**
- [x] `circular_app/security_acceptance.py` -- validate a bounded manifest, execute/reconcile the control matrix, store immutable workspace-scoped results, and expose safe aggregate blockers -- make security evidence repeatable without protected content.
- [x] `circular_app/migrations/*`, `backup.py`, and `migrations/transfer.py` -- persist and preserve manifest/results with workspace ownership and append-only validation -- retain audit evidence across recovery and transfer.
- [x] `workspace.py`, `__main__.py`, `scenarios.py`, and `telemetry.py` -- add the authorized security projection to the existing release checklist and safe operational events -- make mandatory failures visible without expanding write authority.
- [x] Tests and release/runbook checks -- cover the matrix, revocation and cross-tenant denial, redaction/leak failures, idempotency, backup/transfer, and provider-evidence labelling -- prevent unsafe green releases.

**Acceptance Criteria:**
- Given staging or the selected deterministic evidence mode and representative identities, when the security matrix runs, then auth, grants, links, objects, exports, jobs, secrets, and cross-tenant boundaries each have a bounded result.
- Given an unauthorized, revoked, forged-scope, or cross-tenant action, when the test completes, then no sensitive disclosure occurs, the result is denied, and safe audit/correlation evidence is recorded.
- Given any missing, failed, leaked, stale, conflicting, or unlabelled mandatory result, when the release checklist is generated, then its security status is blocked or incomplete and the exact control code/owner/next action is shown without protected data.
- Given all mandatory controls pass, when the checklist is projected, then it reports the evidence mode and scope, separates local from provider-backed evidence, and is ready for Story 6.4’s final decision without authorizing production access itself.

## Implementation Notes

- Approved defaults: persist immutable security evidence; support deterministic local controls plus explicitly labelled provider evidence; use existing domain audit plus durable acceptance records; keep release exceptions for Story 6.4.
- Added schema 15 security acceptance history, workspace-safe transfer/backup preservation, protected checklist integration, safe telemetry fields, and dedicated matrix/route tests.
- The acceptance service records bounded evidence envelopes and never executes a second authorization policy; application controls remain the source of truth.

## Spec Change Log

## Review Triage Log

- Blind Hunter 1 — `false by design`: the acceptance service records bounded results from existing application boundaries; it is intentionally not a second authorization implementation. The design notes and runbook require the caller/operator matrix to exercise those boundaries, and live provider execution is explicitly deferred.
- Blind Hunter 2 — `defer`: provider signatures are shape-validated and evidence identity is retained, but cryptographic verification needs an approved provider key and signed-payload contract; recorded in `deferred-work.md`.
- Blind Hunter 3 — `patch`: provider evidence ID, operator reference, and issued time are now retained in normalized provider results and surfaced through immutable history; the signature contract remains explicitly deferred.
- Blind Hunter 4 — `patch`: transfer validation reconstructs the persisted provider envelope and validates the provider evidence identity instead of passing a bare `validated` flag.
- Blind Hunter 5 — `defer`: manifest revision/source-revision freshness comparison requires an approved current-revision source and policy; the manifest pins both fields when supplied and Story 6.4 owns the release decision.
- Blind Hunter 6 — `patch`: an entity-limited context cannot register a workspace-wide security manifest; explicit entity scope is required and each entity is rechecked against current grants.
- Blind Hunter 7 — `patch`: restricted readers receive only manifests/results whose explicit entity scope is within their current grants; an unscoped or out-of-scope latest manifest returns a safe scope blocker.
- Blind Hunter 8 — `patch`: submitted result actor references must match the authenticated context identity reference.
- Blind Hunter 9 — `defer`: the acceptance record requires safe audit flags/codes for denied controls and does not replace the domain audit subsystem; a centralized audit-event verifier is not specified by this story and remains a release-policy integration item.
- Blind Hunter 10 — `patch`: result input is required to be a list of objects before iteration.
- Blind Hunter 11 — `patch`: owner/next-action metadata is bounded, control-character-free, and rejects content/credential markers; leak scanning covers release surfaces.
- Blind Hunter 12 — `patch`: the checklist route accepts explicit scenario and security manifest/version selectors, so historical scenario projections do not silently attach the latest security run.
- Blind Hunter 13 — `patch`: the staging runbook now specifies the security acceptance matrix, local/provider evidence boundary, mandatory blockers, cross-tenant checks, and Story 6.4 exception ownership; the release verifier checks those markers.
- Edge Case Hunter 1 — `patch`: non-string declared workspace scope is rejected before regex matching.
- Edge Case Hunter 2 — `patch`: mandatory flags must be actual booleans; truthy strings/numbers are rejected.
- Edge Case Hunter 3 — `patch`: scalar and malformed result collections are rejected with a bounded validation error.
- Edge Case Hunter 4 — `false by design`: incomplete results are immutable evidence for the selected manifest version; a changed completion must use a new manifest version rather than silently upgrading history.
- Edge Case Hunter 5 — `defer`: provider cryptographic trust binding is recorded as deferred pending the provider key/protocol decision; the current envelope remains explicitly labelled and bounded.
- Edge Case Hunter 6 — `defer`: safe audit flags are durable acceptance evidence, while authoritative domain audit remains the existing service boundary; the story does not invent a second audit authority.
- Edge Case Hunter 7 — `patch`: manifests must cover all nine required control categories before acceptance.
- Edge Case Hunter 8 — `defer`: timestamp freshness requires an approved maximum-age/clock-skew policy and is recorded in deferred work.
- Edge Case Hunter 9 — `patch`: optional controls may remain incomplete without blocking a ready mandatory gate; denied-audit blocking is now mandatory-control scoped.
- Verification Gap Hunter 1 — `patch`: the route test now proves a failed security version blocks the top-level projection and an explicit historical selector restores the prior ready projection.
- Verification Gap Hunter 2 — `patch`: transfer tests tamper a persisted result fingerprint and assert import rejection.
- Verification Gap Hunter 3 — `patch`: PostgreSQL integration coverage now transfers security manifests/results and verifies append-only deletion behavior when the configured integration URL is available.
- Verification Gap Hunter 4 — `false by design`: the runner is a bounded evidence producer, not a duplicate executor of every domain boundary. The application/service matrix and existing boundary tests are the execution source; the runbook prevents local evidence from being treated as live provider proof.

## Design Notes

The acceptance runner should be a release-evidence producer, not a second authorization implementation. Each control should call the same service boundary used by the application, capture only its safe outcome, and make an unexpected allow as significant as an unexpected disclosure. Provider-backed checks may be represented as a signed/validated operator result envelope only if the selected evidence mode permits it; the local matrix must remain independently runnable.

## Verification

**Commands:**
- `python3 -m unittest tests.test_security_acceptance tests.test_isolation tests.test_identity tests.test_artifacts tests.test_jobs tests.test_worker tests.test_secrets tests.test_runtime tests.test_review_delivery_e2e tests.test_scenarios` -- expected: all security, isolation, audit, redaction, and checklist tests pass.
- `python3 -m unittest discover -s tests` -- expected: full suite passes with only the existing optional integration skip.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- expected: valid staging manifest.
- `python3 scripts/scan_leaks.py` -- expected: `LEAK_SCAN_OK`.
- `python3 scripts/verify_release.py` -- expected: `RELEASE_VERIFY_OK`.
- `git diff --check` -- expected: success.

**Manual checks (if no CLI):**
- Inspect a protected checklist for scope, evidence mode, blockers, owners, next actions, and denial correlation IDs; confirm no source text, tokens, request bodies, or provider responses are present.
