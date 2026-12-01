# Phase 2 Production Platform Contract

**Contract ID:** RBI-CIRCULAR-IMPACT-ANALYZER-PILOT-PLATFORM
**Version:** 1.0.0
**Status:** Approved capability contract; provider gaps listed below remain release blockers for only the affected capability.
**Effective date:** 2026-12-01
**Scope:** One controlled Phase 2 pilot workspace in staging and production.
**Decision authority:** Platform Owner, Security/Compliance Owner, and Operations Owner jointly approve changes to this contract.

This contract records the platform boundary for Stories 1.2–1.4. It does not deploy services, migrate data, create accounts, enable Jira writes, or authorize production customer data. The application remains a modular monolith: web and worker processes use the same owner-module commands and authorization checks.

## Contract summary

| Dimension | Decision | Owner | Verification |
|---|---|---|---|
| Hosting | AWS pilot infrastructure | Platform Owner | Review the deployed account, IaC target, and AWS region before staging sign-off |
| Region | `ap-south-1` (Mumbai) for pilot services and primary data | Platform Owner | Deployment manifest and provider console must show `ap-south-1`; any exception requires a contract revision |
| Web compute | Containerized application process on managed AWS compute; web and worker are separate services. Exact compute service remains an approved implementation decision. | Platform Owner | Staging deployment proves separate service definitions, configuration, scaling, and health checks |
| Database | Managed PostgreSQL, private-network only. An AWS managed PostgreSQL service is the implementation target, not an approved resource-selection decision. | Data Owner | Verify encrypted connection, private reachability, schema migration state, backup policy, and workspace authorization tests |
| Object storage | Private, versioned, encrypted S3-compatible object storage with a customer-managed key. An AWS-compatible object service is the implementation target, not an approved resource-selection decision. | Data Owner | Verify bucket policy, encryption, versioning, object-key workspace scoping, and denied cross-workspace access |
| Identity | Hosted OIDC-compatible identity; staging and production use separate tenants/configuration and credentials | Security Owner | Verify issuer, audience, expiry, revocation, MFA policy, and environment-specific client configuration before identity enablement |
| Secrets | Managed secrets service with one secret namespace and encryption key per environment. The AWS secrets service is an implementation target, not an approved resource-selection decision. | Security Owner | Scan source, image, logs, telemetry, and backups; prove workload identity can read only its environment's secrets |
| Queue | Managed durable queue with redelivery and dead-letter handling. An AWS managed queue is the implementation target, not an approved resource-selection decision. | Processing Owner | Inject a worker failure and verify durable retry, dead-letter routing, correlation, and no duplicate workflow state |
| Worker | Separate managed worker service consuming only its environment's queue. An AWS managed container worker is the implementation target, not an approved resource-selection decision. | Processing Owner | Verify worker can use owner-module commands, rechecks authorization, and cannot access another environment's queue or data |
| WSGI runtime | Pinned Gunicorn serving `circular_app.wsgi:app`; the development `wsgiref` server is local-only | Runtime Owner | CI imports the exact entry point and staging serves liveness/readiness through the production process |
| TLS ingress | Approved managed TLS ingress with a certificate-managed HTTPS endpoint; Gunicorn is private and never the edge. The AWS ingress service is an implementation target, not an approved resource-selection decision. | Platform Owner | Verify HTTPS certificate, redirect/policy, TLS minimum, security groups, and no public Gunicorn listener |
| Telemetry | Structured operational events and metrics only: safe IDs, stage, duration, outcome, retries, and correlation IDs | Operations Owner | Redaction test and log review prove no document text, PRD content, request body, password, token, or provider secret |

The AWS service descriptions above are non-binding implementation targets within the approved AWS hosting decision. They do not authorize resource creation or silently select a provider service. The Platform Owner must record an approved service-selection decision before Story 1.3 provisions resources; any replacement must preserve the capability, security, isolation, and recovery requirements in this document.

## Environment and data boundaries

| Environment | Purpose | Data and credentials | Network and release boundary | Owner / verification |
|---|---|---|---|---|
| Development | Local feature work | Synthetic or developer-owned fixtures only; local credentials | Loopback application and developer-controlled files; never a production edge | Maintainer verifies no production credential is required |
| Test/CI | Automated validation | Synthetic fixtures and ephemeral credentials | Isolated CI job, disposable database/storage, no production network access | Release Owner verifies job isolation and secret masking |
| Staging | Release candidate and recovery rehearsal | Staging-only workspace, identity tenant, database, bucket, queue, secrets, and integrations | Separate AWS account or equivalent hard boundary from production; HTTPS ingress only | Operations Owner runs environment-boundary and probe checks |
| Production | Controlled pilot | Pilot customer data only after release gates; production-only identity, database, bucket, queue, secrets, and integrations | Separate AWS account from staging; private data services; approved TLS ingress | Platform and Security Owners approve evidence before data admission |

No environment may read another environment's database, object bucket, queue, identity tenant, or secret namespace. Object keys, queue payloads, relational records, exports, worker jobs, and telemetry carry or derive a workspace scope. Authorization is rechecked before serving derived artifacts or executing queued work. A failed isolation test blocks the affected environment from release.

## Operational targets and release gates

| Control | Pilot target | Owner | Verification evidence | Gate |
|---|---|---|---|---|
| Retention | Operational logs: 30 days maximum and content-free. Workspace evidence, generated drafts, approvals, exports, and audit records remain while active or referenced; an approved customer retention schedule is required before production data admission. Eligible items are evaluated daily and purge completion is recorded. | Data Owner | Retention configuration, daily evaluation report, purge audit, and customer data agreement | Missing schedule or failed purge blocks production data admission; it does not block packaging or staging runtime work |
| RPO | 24 hours maximum for the pilot transactional and object data set | Data Owner | Backup timestamp, selected restore point, integrity manifest, and measured restore drill | A restore point older than 24 hours blocks pilot release |
| RTO | 4 hours maximum from declared recovery start to verified service readiness | Operations Owner | Recovery timeline, readiness result, authorization check, audit check, and representative-flow result | A drill exceeding 4 hours blocks pilot release |
| Tenant isolation | Zero cross-workspace reads or writes across HTTP, artifacts, exports, queue jobs, and worker access | Security Owner | Positive and negative authorization tests for two workspaces and two entities | Any leakage or bypass blocks the affected release |
| Transport and storage encryption | HTTPS at ingress; encrypted database connections/storage; encrypted object storage and backups | Platform Owner | TLS scan, database/storage encryption settings, and backup inspection | Missing encryption blocks staging and production |
| Telemetry safety | Zero customer document text, PRD text, request bodies, passwords, tokens, or provider secrets in standard telemetry | Operations Owner | Automated redaction tests plus sampled log review | Any sensitive content blocks release and requires incident handling |
| Health validation | Liveness `200`; readiness `200` only when required schema/data service is available; dependency failure returns safe `503` | Runtime Owner | Probe output, failure-injection result, and bounded request-ID evidence | Failed or unsafe probes block deployment |
| Rollback | Restore the previous known-good application/configuration pair without deleting workflow state | Release Owner | Staging rollback rehearsal, probe/auth/audit/representative-flow checks | Failed rollback evidence blocks production promotion |

Production admission requires all applicable gates above plus a completed provider-gap decision record. Staging packaging, health, and rollback work may proceed when a gap is explicitly isolated to a later capability.

## Ownership and verification protocol

- **Platform Owner:** AWS accounts, region, network, compute, ingress, environment boundaries, and deployment target.
- **Runtime Owner:** Python runtime, pinned dependencies, Gunicorn entry point, health/readiness behavior, and configuration fail-closed behavior.
- **Data Owner:** PostgreSQL, object storage, backup/restore, retention, purge, integrity, and RPO/RTO evidence.
- **Security Owner:** OIDC configuration, MFA and revocation policy, secrets, encryption, and tenant-isolation evidence.
- **Processing Owner:** queue, worker, retry/dead-letter behavior, idempotency, and authorization rechecks.
- **Operations Owner:** telemetry, alerting, incident correlation, release evidence, and recovery coordination.
- **Release Owner:** CI gates, promotion decision, rollback rehearsal, and artifact/configuration pairing.

Every verification record must include contract version, environment, UTC timestamp, responsible owner, safe correlation ID, commands or probe names, result, and linked evidence location. It must not include credentials, customer document content, PRD text, or request bodies.

## Provider gaps and blockers

| Gap | Impact | Owner | Decision deadline / evidence | Blocks |
|---|---|---|---|---|
| Exact AWS service selections for managed compute, PostgreSQL, object storage, secrets, queue/worker, and TLS ingress are not separately approved by Story 1.1 | Provisioning cannot begin from a guessed product mapping, even though the AWS region and capability choices are approved | Platform Owner | Before Story 1.3 provisioning; record the selected services, private-network design, encryption settings, and staging-boundary evidence | Resource provisioning only; does not block Story 1.2 packaging or provider-neutral contract validation |
| Hosted OIDC provider and tenant/MFA policy are not named in the approved story decisions | Identity cannot be claimed production-ready until issuer, audience, revocation, MFA, data terms, and separate staging/production tenants are approved | Security Owner | Before Story 3.1 identity enablement; record provider security review and staging login/revocation test | Hosted identity enablement and production admission; does not block Story 1.2 packaging or isolated runtime probes |
| Exact managed PostgreSQL engine major version, instance tier, and backup retention are not fixed by this contract | Database deployment sizing and migration compatibility remain unverified | Data Owner | Before Story 2.1/2.4 deployment; record supported engine version, backup settings, and restore evidence | Database migration and recovery readiness; does not block the Gunicorn package or provider-neutral staging contract |
| Customer-specific workspace evidence retention duration and provider data-use terms are not yet approved | Purge timing and production data admission cannot be asserted for a real tenant | Data Owner with Security Owner | Before pilot customer data admission; record signed data agreement, retention schedule, and provider terms | Production customer-data admission and purge gate; does not block synthetic staging validation |

These are explicit gaps, not implicit choices. A provider or service gap blocks only the affected capability. No downstream story may silently replace a gap with a new provider decision.

## Conflict resolution and source authority

| Potential conflict | Resolved decision | Authority and verification |
|---|---|---|
| Architecture leaves provider and deployment details as assumptions; Story 1.1 requires a pilot contract | Use the frozen Story 1.1 decisions: AWS `ap-south-1`, managed PostgreSQL, encrypted S3-compatible object storage, hosted OIDC, managed queue/worker, pinned Gunicorn, and approved TLS ingress. The AWS service targets in this document are implementation targets, not permission to create resources. | Frozen Story 1.1 intent is authoritative for this contract; review this table whenever a planning artifact changes |
| README documents local SQLite and WSGI development behavior; production requires managed services and an edge | Keep local SQLite/wsgiref for development only. Production uses the services and ingress in this contract and `circular_app.wsgi:app`. | README's explicit development-versus-production boundary plus the WSGI import/probe verification |
| A later provider proposal conflicts with this contract | Do not deploy it. Record the proposal, capability/security/recovery impact, owner, and replacement decision in a new contract version before implementation. | Platform Owner and Security/Compliance Owner approval; contract-diff review is required |

Unresolved conflicts block the affected downstream implementation. The current contract has no unresolved conflict within the approved capability set; the provider gaps above remain explicit blockers where noted.

## Story handoff and non-goals

Story 1.2 may pin the supported Python/Gunicorn runtime and build artifact against `circular_app.wsgi:app`. Story 1.3 may provision only isolated staging with synthetic data and environment-specific credentials. Story 1.4 may define CI, health, rollback, and recovery evidence against this contract. Stories 2.x–3.x must close the listed data and identity gaps before production customer data is admitted.

This contract does not authorize resource creation, live migration, external account creation, Jira writes, customer-data onboarding, or a change to authorization/evidence-pinning rules.
