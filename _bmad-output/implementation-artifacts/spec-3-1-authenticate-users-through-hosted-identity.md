---
title: 'Authenticate users through hosted identity'
type: 'feature'
created: '2026-12-01'
status: 'done'
route: 'dispatch'
baseline_commit: '1881e52bf469c37c15e520448f6a4ed76f4b2c72'
review_loop_iteration: 1
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-3-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/platform-contract-phase2.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-1-1-record-the-production-platform-contract.md'

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The application currently authenticates static local accounts through HTTP Basic credentials. It has no verified hosted identity, token signature validation, revocation behavior, or safe identity reference for audit events, so it cannot provide production-grade user authentication.

**Approach:** Add a provider-neutral hosted OIDC authentication boundary that validates bearer identity before session creation, normalizes a safe identity reference and claims needed by authorization, fails closed on invalid or revoked identities, and preserves local Basic authentication only as an explicitly bounded development/test mode. Provider-specific enablement remains gated by the approved identity decision and staging evidence.

## Boundaries & Constraints

**Always:** Validate signature through trusted JWKS, issuer, audience, expiry, required claims, and environment configuration before creating a session; keep staging and production identity configuration separate; emit only safe identity reference, outcome, request ID, and timestamp; return generic denial responses; recheck authorization through the existing account/entity boundary.

**Never:** Accept unsigned or algorithm-confusion tokens, trust claims from an unverified token, log bearer tokens or request bodies, use a guessed provider as an approved production decision, remove local development tests, or bypass workspace/entity authorization after authentication.

**Approved decisions:** Use AWS Cognito as the hosted OIDC provider, map verified identities to the existing named-account records, and enforce application-side revocation through a denylist/session store for immediate deprovisioning.

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|----------------------------|----------------|
| VALID_TOKEN | Signed bearer token with approved issuer, audience, expiry, and required claims | Normalized identity is available to the request and safe authentication telemetry is emitted | Missing or invalid claims produce generic `401` without protected-resource disclosure |
| INVALID_TOKEN | Expired, wrong issuer/audience, bad signature, unsupported algorithm, or malformed token | No session or account context is created | Fail closed with bounded safe error and no token logging |
| REVOKED_IDENTITY | Previously valid identity no longer active under configured revocation policy | Protected request is denied | Emit only safe denial outcome; do not reveal whether a workspace/resource exists |
| LOCAL_DEVELOPMENT | Explicit local/test configuration using named accounts | Existing Basic-auth tests and loopback workflow remain available | Production configuration rejects missing hosted-identity settings |

</frozen-after-approval>

## Code Map

- `circular_app/access.py` -- existing `Account`, entity grants, and local Basic authentication; preserve authorization semantics and isolate the new identity adapter here or beside it.
- `circular_app/__main__.py` -- request authentication gate, account/role propagation, generic `401` handling, CSRF/session behavior, and safe request events.
- `circular_app/config.py` and `circular_app/wsgi.py` -- production configuration validation and application construction; add hosted-identity configuration only after provider decisions are approved.
- `circular_app/telemetry.py` -- bounded request IDs and redacted event fields; reuse for authentication outcomes.
- `tests/test_runtime.py`, `tests/test_intake.py`, `tests/test_review_delivery_e2e.py` -- current authentication and authorization regression coverage.
- `deployment/staging/template.json`, `deployment/staging/staging_entrypoint.py` -- existing staging identity resource/configuration boundary; do not claim it is approved provider evidence.

## Tasks & Acceptance

**Execution:**
- [x] Add the selected OIDC configuration and verified-identity adapter without changing domain authorization rules.
- [x] Validate signed bearer tokens, issuer, audience, expiry, required claims, and revocation behavior with deterministic fake-provider tests.
- [x] Integrate normalized identity and safe authentication telemetry into the WSGI request gate while preserving explicit local development mode.
- [x] Add negative and positive tests for malformed, expired, wrong-issuer/audience, unsupported-algorithm, revoked, and valid identities.
- [x] Document provider configuration, environment separation, and live staging evidence requirements.

**Acceptance Criteria:**
- Given a valid signed identity from the approved configuration, when a protected request is made, then a normalized identity is created before authorization and the request proceeds only within its workspace/entity grants.
- Given an invalid, expired, revoked, or incorrectly scoped token, when a protected request is made, then access is denied generically and no protected data or token is disclosed.
- Given an authentication event, when telemetry is emitted, then it contains only safe identity reference, outcome, request ID, and timestamp.
- Given local development mode, when the explicit local account configuration is used, then existing tests/workflows continue to function without enabling that mode in production.

## Implementation Notes

- Added a dependency-free Cognito-compatible OIDC boundary in `circular_app/identity.py`: strict RS256/JWKS verification, issuer/audience/expiry/token-use checks, safe identity references, and reload-on-read subject/JTI revocation.
- Added explicit `development`/`test` local mode and fail-closed `staging`/`production` hosted-identity configuration in `circular_app/config.py` and `circular_app/wsgi.py`; hosted subjects map to the existing named `Account` records through the optional `identity` field.
- Integrated the verified account into the existing role/entity authorization path and added redacted authentication events containing only identity reference, outcome, request ID, and UTC timestamp.
- Added deterministic fake-JWKS/token coverage and staging secret materialization/preflight documentation. The deployment remains synthetic-only and does not claim live Cognito evidence.
- Review hardening added finite NumericDate and scalar-claim checks, token-purpose/audience binding, bounded JWKS refresh/unknown-key handling, fail-closed revocation-file reads, atomic logout revocation, explicit WSGI environment selection, duplicate identity rejection, and exact staging Cognito pool/client bindings.

## Spec Change Log

## Review Triage Log

| Finding | Verdict / disposition |
|---------|----------------------|
| Staging web task omitted the accounts secret required by the bootstrap wrapper | high / fixed by wiring `RBI_STAGING_ACCOUNTS_JSON` from the staging-only secret and adding manifest assertions. |
| Hosted identity configuration could accept a different Cognito pool/client than the stack-created staging tenant | high / fixed by binding template issuer/audience to `StagingUserPool` and `StagingUserPoolClient`, then checking secret values against them. |
| Missing or malformed revocation data could fail open; logout did not revoke the current bearer | high / fixed with fail-closed reads, atomic denylist writes, and OIDC logout revocation. Shared multi-task durability remains provider/operator evidence. |
| Non-finite time values, malformed scalar claims, token-purpose confusion, invalid RSA signatures, and unbounded unknown-key pressure | high / fixed with strict claim typing, finite NumericDate checks, purpose-specific audience checks, modulus/signature bounds, bounded key refresh state, and redirect rejection. |
| Duplicate or conflicting hosted identity mappings could select the first account | medium / fixed by rejecting duplicate configuration and ambiguous subject/username resolution. |
| Request-level denial, entity-scope, revocation, access-token, WSGI factory, and staging wiring tests were incomplete | medium / fixed with focused request, scoped-authorization, revocation, access-token, factory, and manifest coverage. |
| Live Cognito login, MFA, shared durable staging revocation across tasks, and production boundary evidence | defer / requires authorized provider resources and operator-run evidence; local tests do not claim it. |
| Unused staging application/database secret materialization | defer / belongs to the managed secrets/credential-rotation story; no secret values are committed or logged. |

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- all existing and identity tests pass.
- `python3 -m compileall -q circular_app deployment scripts tests` -- no syntax errors.
- `python3 scripts/verify_release.py` -- release contracts remain valid.
- `git diff --check` -- no whitespace errors.

**Results:** The full suite passed (151 tests, 1 optional integration skip). Release verification returned `RELEASE_VERIFY_OK`; the staging manifest validator returned `STAGING_MANIFEST_OK`; the hash-locked dependency dry-run completed successfully. Focused identity, runtime, and staging tests cover valid/invalid claims, token purpose, entity grants, revocation, logout, generic denial, Cognito bindings, and local-mode compatibility. Live Cognito login, MFA, shared multi-task revocation, and production/staging boundary evidence remain operator-owned release checks.
