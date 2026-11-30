---
title: 'Production runtime and health hardening'
type: 'feature'
created: '2026-11-30'
status: 'done'
route: 'dispatch'
baseline_commit: '1862b0286b19a3cc71653d8564050933c50e5192'
review_loop_iteration: 0
context:
  - `/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/planning-artifacts/architecture/architecture-RBI Circular Impact Analyzer-2026-11-29/ARCHITECTURE-SPINE.md`
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The MVP is functional but its only executable server is the development `wsgiref` bootstrap. It has no production app entrypoint, fail-fast runtime configuration contract, health/readiness probes, request correlation, or structured operational events safe for a document-sensitive workspace.

**Approach:** Add an environment-driven production WSGI factory, explicit liveness and readiness endpoints, and redacted JSON operational telemetry with request IDs. Keep the current local CLI as a development convenience and make the production boundary explicit without changing workflow permissions or document behavior.

## Boundaries & Constraints

**Always:** Fail startup on invalid production paths, account configuration, or retention settings; keep health responses free of document and secret content; let probes run without user authentication but expose only status; emit request IDs and structured events without request bodies, extracted text, credentials, or provider tokens; preserve the existing local CLI and all current authorization behavior.

**Never:** Treat the development server as a production edge; redesign identity, add password hashing or hosted SSO; introduce object storage, migrations, backup/purge jobs, CI, or live-provider enablement in this slice; make health endpoints a data-access bypass.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| Valid production boot | Absolute data directory and valid named-account file | `circular_app.wsgi:app` builds a WSGI application | Fail before serving if configuration cannot be loaded |
| Invalid production config | Missing account file, relative data path, malformed retention value, or invalid account entry | Startup is rejected with a safe configuration error | Do not print passwords or continue with generated credentials |
| Liveness | Unauthenticated `GET /health/live` | `200` JSON status with no workspace data | Never require Basic Auth |
| Readiness | Unauthenticated `GET /health/ready` with a healthy/unavailable database | `200` when schema access succeeds; `503` when it fails | Return a generic safe status and log the failure without SQL/content |
| Correlated request | Authenticated or rejected request with/without a valid incoming request ID | Response includes a bounded request ID and telemetry contains method, route, status, actor outcome, and duration | Generate a fresh ID for missing or invalid input; never echo unbounded input |

</frozen-after-approval>

## Code Map

- `circular_app/__main__.py:240-576` — current WSGI application factory and development bootstrap; add probe routing and preserve the local CLI behavior.
- `circular_app/access.py:20-49` — named-account validation and authentication; reuse it for production startup validation without changing credential semantics.
- `circular_app/sources.py:263-319` — `Store` schema initialization and `connect()`; use its connection for readiness checks.
- `circular_app/delivery.py:147-180` — existing environment-validation style for runtime configuration errors.
- `README.md` — document the production WSGI entrypoint, required environment, probes, and development-server boundary.
- `tests/test_review_delivery_e2e.py` and `tests/test_intake.py` — existing authenticated WSGI fixtures and security expectations to preserve.

## Tasks & Acceptance

**Execution:**
- [x] `circular_app/config.py` — add strict production runtime configuration parsing for absolute data and account paths plus existing retention validation — fail closed before app construction.
- [x] `circular_app/wsgi.py` — expose `app` and a testable factory that loads named accounts, initializes the store, and configures safe operational logging — provide the deployable WSGI boundary.
- [x] `circular_app/telemetry.py` — add bounded request-ID handling and redacted structured event emission — make operational signals safe for document-sensitive traffic.
- [x] `circular_app/__main__.py` — add `/health/live` and `/health/ready`, request correlation headers, and response telemetry — keep all existing routes and role gates unchanged.
- [x] `tests/test_runtime.py` — cover boot validation, probe status/auth behavior, correlation, readiness failure, and telemetry redaction — lock the production contract.
- [x] `README.md` — document production-server usage, required variables, and probe endpoints — prevent accidental use of the development server at the edge.

**Acceptance Criteria:**
- Given valid production configuration, when a supported WSGI server imports `circular_app.wsgi:app`, then the application initializes with named accounts and the configured data directory.
- Given invalid production configuration, when the WSGI factory starts, then it fails closed with a safe error and does not generate or print credentials.
- Given an unauthenticated request to `/health/live` or `/health/ready`, when the process and database are healthy, then the endpoint returns JSON `200` without exposing workspace data.
- Given a readiness dependency failure, when `/health/ready` is requested, then it returns JSON `503` and does not leak SQL errors, paths, secrets, or document content.
- Given any request, when it completes, then the response has a bounded `X-Request-ID` and the structured event contains no body, source text, password, token, or provider secret.
- Given existing analyst, Compliance, Product, and Audit flows, when the hardened app serves them, then existing authorization and all prior tests remain green.

## Implementation Notes

- Added `RuntimeConfig` and `circular_app.wsgi:app` as a fail-fast production boundary. The local `wsgiref` command remains development-only and now prints an explicit warning.
- Added unauthenticated liveness/readiness probes. Readiness checks the existing SQLite file and all runtime-owned tables instead of allowing an empty recreated database to report healthy.
- Added bounded request IDs, route normalization, JSON operational events, and a generic correlated 500 response. Telemetry allowlists fields and never records request bodies or document content.
- Production data and named-account paths must be absolute and inaccessible to group/other users. Hosted identity, object storage, migrations, packaging, and backup/purge operations remain deferred.

## Review Triage Log

| Verdict | Finding | Evidence / route |
|---|---|---|
| medium → patch | Readiness accepted any SQLite file after `SELECT 1`. | Readiness now rejects a missing database and requires all six runtime tables; tests cover missing-file and healthy paths. |
| medium → patch | Unhandled request errors bypassed correlation and telemetry. | The application now wraps the handler with a generic 500 response carrying the request ID; a regression test verifies no exception text is exposed. |
| medium → patch | `create_app(env=...)` could inherit a different process retention value when the supplied environment omitted it. | An explicit retention sentinel distinguishes omitted application arguments from an intentional `None`; the WSGI factory passes the supplied configuration value. |
| medium → patch | Production data and account paths did not enforce restrictive permissions. | Configuration rejects group/other access on both paths, preserving plaintext-account safety for the current MVP. |
| medium → patch | Plaintext account files were only existence-checked. | The same permission guard rejects account files readable by group or other users. |
| medium → defer | The README names Gunicorn without a pinned installable dependency or deployment manifest. | Packaging and CI were explicitly split from this runtime slice; settle the supported server/version in the next deployment-infrastructure story. |
| medium → patch | Production instructions did not require encrypted transport. | README now requires TLS termination at an approved reverse proxy or managed ingress and forbids direct untrusted exposure. |
| medium → defer | Migrations, backup/restore, purge, and lifecycle operations remain absent. | These were explicitly split into the next data-operations slice; the current runtime fails closed on schema absence but does not claim disaster recovery. |
| medium → patch | Raw arbitrary `PATH_INFO` could enter telemetry. | Telemetry now logs only known route templates or `/unmatched`; a regression test proves credential-like paths are not logged. |
| medium → patch | The edge-case review repeated the schema-less-database readiness defect. | Same verified root cause; retained as a separate row per review protocol and fixed by the schema-aware readiness guard. |
| medium → patch | The production WSGI import path lacked an invalid-configuration subprocess test. | Added a fresh-process import test that confirms invalid named accounts fail closed without printing the password. |
| low → patch | Retention upper-bound and malformed-value validation lacked regression coverage. | Added tests for `9999`, `10000`, and nonnumeric input. |
| low → patch | Missing request IDs lacked direct response/telemetry assertions. | Added assertions that an omitted header produces a bounded ID propagated to the event and response. |
| low → patch | Healthy probe tests did not enforce the complete response contract. | Tests now require exact safe JSON bodies for both healthy probes. |
| medium → patch | The verification-gap review repeated the schema-readiness defect. | Same verified root cause; retained as a separate row and covered by the readiness fix and missing-file test. |

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` — expected: all existing and runtime tests pass.
- `python3 -m compileall -q circular_app tests` — expected: no compilation errors.
- `git diff --check` — expected: no whitespace errors.
- Import the production WSGI factory with a temporary valid account file and issue probe requests — expected: safe `200/503` JSON contracts.

**Results:** Targeted runtime suite passed (7 tests). Full suite passed (85 tests). `compileall` and `git diff --check` passed. Fresh-process invalid WSGI import, healthy probes, missing-database readiness, request correlation, safe route logging, and generic 500 handling are covered by tests.

**Manual checks:**
- Start behind a supported WSGI server in a non-production fixture and confirm the development server warning, probe behavior, request ID propagation, and absence of credentials/document text in emitted logs.
