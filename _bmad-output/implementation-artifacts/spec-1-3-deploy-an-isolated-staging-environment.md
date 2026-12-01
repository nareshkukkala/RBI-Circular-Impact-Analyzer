---
title: 'Deploy an isolated staging environment'
type: 'feature'
created: '2026-12-01'
status: 'done'
route: 'dispatch'
baseline_commit: '58b85df82237d82937757f2a0a68b9f1490023aa'
review_loop_iteration: 0
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-1-context-phase2.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/platform-contract-phase2.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The repository now produces a pinned production artifact, but it has no deployable staging boundary. Without isolated data, credentials, encrypted ingress, and environment checks, production behavior cannot be validated safely.

**Approach:** Add the approved staging deployment definition and its validation harness for AWS `ap-south-1`. The staging path will use the Story 1.2 artifact, keep web and worker processes separately configurable, fail closed on missing configuration, expose only safe health probes, and prove that staging cannot read production data, credentials, origins, or integration endpoints.

**Decisions:** Use ECS Fargate for separate web and worker services; RDS PostgreSQL 16; private versioned S3; Secrets Manager; SQS with a dead-letter queue; ALB with ACM-managed HTTPS; Cognito User Pool as the staging OIDC tenant; and CloudWatch for redacted operational logs and metrics. Use a separate AWS staging account with a dedicated VPC/private subnets, staging DNS/certificate configuration, and staging-only IAM roles, keys, stores, queues, secrets, and synthetic fixtures. Keep Jira disabled and use synthetic integration fixtures until Epic 5 authorizes a sandbox.

## Boundaries & Constraints

**Always:** Preserve `circular_app.wsgi:app`, the fail-closed `RuntimeConfig` contract, private data services, HTTPS-only ingress, staging-only synthetic data and credentials, safe telemetry, workspace/entity authorization, and the platform contract's separate-environment boundary. Keep any deployment manifest and secret references versioned without storing secret values.

**Never:** Apply infrastructure to a live AWS account in this story, admit customer or production data, enable live Jira writes, use the development `wsgiref` server as an edge, weaken authorization, or store secret values in the repository. The deployment definition must remain reviewable and must fail before resource changes when required approval or secret references are absent.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| STAGING_DEPLOY | Built artifact, approved service map, and staging-only configuration | Deployment definition targets `ap-south-1`, private data services, HTTPS ingress, and separate web/worker processes | Missing approval or secret reference blocks deployment before resource changes |
| INVALID_CONFIG | Missing path, account, secret, origin, or environment marker | Startup fails closed without defaults, generated credentials, or secret output | Return safe failure code and preserve redacted correlation evidence |
| HEALTHY_STAGING | Running staging with synthetic fixtures | Liveness is `200`, readiness reflects database/schema availability, and the production WSGI callable serves probes | Dependency failure returns safe `503` without internal details |
| ENVIRONMENT_BOUNDARY | Staging workload or fixture attempts production-origin, credential, bucket, queue, or database access | Access is denied and the test records no cross-environment data | Any permitted cross-boundary access blocks staging sign-off |

</frozen-after-approval>

## Code Map

- `pyproject.toml`, `requirements-prod.lock`, `runtime.txt` -- artifact and runtime inputs supplied by Story 1.2.
- `circular_app/wsgi.py` and `circular_app/config.py` -- production callable and fail-closed configuration boundary to preserve.
- `circular_app/__main__.py` -- liveness/readiness behavior and required runtime schema checks.
- `circular_app/access.py` and `circular_app/telemetry.py` -- account loading, authorization, and redacted operational events.
- `platform-contract-phase2.md` -- staging, TLS, provider-gap, ownership, and environment-boundary authority.
- `phase-2-epics.md` -- Story 1.3 acceptance criteria and dependency on the platform contract.

## Tasks & Acceptance

**Execution:**
- [x] `deployment/` or the approved infrastructure manifest location -- define isolated staging resources, private data paths, HTTPS ingress, separate web/worker configuration, and secret references after service approval.
- [x] `tests/test_staging_deployment.py` -- verify environment separation, fail-closed configuration, safe probes, and no secret values in manifests or logs.
- [x] `README.md` and staging runbook -- document deploy, probe, boundary-test, and teardown commands without real credentials.
- [x] Phase 2 tracker -- mark Story 1.3 complete only after staging evidence is recorded.

**Acceptance Criteria:**
- Given a built artifact and approved platform decisions, when staging is deployed, then it uses staging-only data and credentials behind encrypted ingress with separate web and worker processes.
- Given missing or invalid configuration, when staging initializes, then it fails closed without default credentials or sensitive output.
- Given healthy staging, when probes and environment-boundary tests run, then liveness/readiness pass as documented and production origins, credentials, and data stores are unreachable.

## Implementation Notes

- Added an AWS CloudFormation staging boundary for `ap-south-1` with separate ECS Fargate web/worker services, private RDS PostgreSQL 16, encrypted/versioned S3, SQS/DLQ, Secrets Manager references, Cognito, ALB/ACM TLS, VPC isolation, and CloudWatch logs.
- Added an offline preflight validator that checks staging markers, separate account/origin boundaries, secret ARN ownership, runtime paths, manifest resources, safe Jira state, and redacted failure codes without contacting AWS.
- Added a staging bootstrap entrypoint that consumes the staging accounts secret, validates it, writes a mode-0600 temporary account file, removes the raw secret from the process environment, and starts the requested production command.
- Hardened the review boundary with private-only security-group egress plus VPC endpoints, readiness-based ALB/container health checks, scoped task permissions, KMS log-delivery access, canonical origin validation, malformed-manifest handling, and temporary-file cleanup on startup failure or process exit.
- No live AWS resources or external accounts were created; the runbook requires an authorized operator to review and execute a change set.

## Review Triage Log

| Reviewer finding | Verdict | Evidence or follow-up |
|---|---|---|
| Private workload egress was open through NAT. | Fixed | Security groups now restrict egress to the VPC CIDR and required private VPC endpoints are declared. |
| RDS was provisioned while the application still uses SQLite. | Deferred | The adapter/migration belongs to Epic 2; the deferral is recorded in `deferred-work.md`. |
| Cognito was provisioned but not integrated with application sessions. | Deferred | Hosted identity and membership behavior belong to Epic 3; the deferral is recorded. |
| Secret ARN account ownership was not enforceable by CloudFormation alone. | Fixed/Deferred | Offline preflight binds secret ARNs to the staging account; live provider ownership remains Story 1.4 evidence. |
| Certificate and hosted-zone ownership require live account evidence. | Deferred | Runbook review and Story 1.4 live validation own this check. |
| Runbook preflight paths and variables did not match runtime requirements. | Fixed | Runbook now creates the mode-700 data directory and mode-600 accounts file and exports the complete staging environment. |
| Temporary account material could survive invalid startup. | Fixed | Bootstrap removes the temporary file on validation and process-start failures. |
| Health checks were liveness-only. | Fixed | ALB and container checks use `/health/ready`. |
| Cross-environment tests are static rather than live AWS boundary tests. | Deferred | Live denial evidence is explicitly an authorized-operator/Story 1.4 action. |
| Malformed manifests could raise raw key errors. | Fixed | Validator converts malformed resource shapes to safe staging error codes. |
| KMS policy lacked CloudWatch Logs delivery access. | Fixed | The staging key policy includes the regional CloudWatch Logs service principal and encryption-context restriction. |
| Bootstrap CLI path was not exercised. | Fixed | Tests patch the requested subprocess and verify startup ordering and cleanup. |
| IAM isolation lacked assertions. | Fixed | Tests verify scoped task resources and deny open egress. |
| Offline preflight was not runnable from the documented runbook. | Fixed | The documented synthetic environment now produces `STAGING_PREFLIGHT_OK`. |
| Jira enablement could bypass a simple serialized-text blacklist. | Fixed | Validator rejects any task environment value other than literal `0` and rejects Jira secret markers. |
| Worker could receive raw accounts secret material unnecessarily. | Fixed | Worker task no longer receives the accounts JSON secret; only the web bootstrap materializes the account file. |
| IAM policy regressions were not covered. | Fixed | Static tests assert the three scoped task policy statements and named staging resources. |
| Required approval/environment parameter constraints could weaken. | Fixed | Validator requires exact allowed values and no unsafe defaults. |
| CIDR input validation is not exhaustive offline. | Deferred | CloudFormation input validation and live deployment review remain the provider-owned gate. |
| Arbitrary high-entropy secret literals are not provable offline. | Deferred | Release secret scanning and live provider validation are recorded for Story 1.4. |
| Live logs, probes, boundary I/O, and certificate ownership remain unverified. | Deferred | No live AWS apply was authorized; the runbook captures the operator evidence required next. |

## Verification

**Commands:**
- `python3 -m unittest tests.test_staging_deployment tests.test_runtime` -- expected: staging boundary, fail-closed, and probe tests pass.
- `python3 -m unittest discover -s tests` -- expected: full suite passes.
- `python3 -m compileall -q circular_app deployment tests` -- expected: no compilation errors.
- `git diff --check` -- expected: no whitespace errors.

**Results:** Focused staging/runtime tests passed (20 tests); the full suite passed (109 tests); the CloudFormation JSON parsed, offline preflight returned `STAGING_PREFLIGHT_OK` for synthetic staging inputs, the Jira guard test passed, and compilation plus `git diff --check` passed. Live AWS change-set execution and probe evidence remain operator actions documented in the runbook.
