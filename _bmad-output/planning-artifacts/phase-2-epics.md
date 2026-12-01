---
title: 'RBI Circular Impact Analyzer — Phase 2 Production Pilot'
type: 'epics-and-stories'
phase: 2
status: 'final'
created: '2026-11-30'
stepsCompleted:
  - step-01-validate-prerequisites
  - step-02-design-epics
  - step-03-create-stories
  - step-04-final-validation
inputDocuments:
  - '_bmad-output/planning-artifacts/prds/prd-RBI Circular Impact Analyzer-2026-11-28/prd.md'
  - '_bmad-output/planning-artifacts/architecture/architecture-RBI Circular Impact Analyzer-2026-11-29/ARCHITECTURE-SPINE.md'
  - '_bmad-output/planning-artifacts/ux-designs/ux-RBI Circular Impact Analyzer-2026-11-29/DESIGN.md'
  - '_bmad-output/planning-artifacts/ux-designs/ux-RBI Circular Impact Analyzer-2026-11-29/EXPERIENCE.md'
  - '_bmad-output/implementation-artifacts/deferred-work.md'
  - '_bmad-output/implementation-artifacts/spec-production-runtime-hardening.md'
  - '_bmad-output/implementation-artifacts/sprint-status.yaml'
---

# Phase 2: Production Pilot Readiness

## Outcome

Move the validated local MVP to a controlled, recoverable, observable production pilot for one tenant or workspace without weakening authorization, evidence traceability, audit history, or approval gates.

## Epic List

### Epic 1: Deploy a reproducible pilot environment

Operators can deploy the application consistently to staging and production with pinned dependencies, TLS, health checks, environment separation, CI, rollback, and runbooks.

**Covers:** NFR-01, NFR-05, NFR-07; Architecture AD-7.

### Epic 2: Protect, retain, and recover workspace evidence

Operators can store documents securely, apply retention and purge policies, back up workspace state, and restore it through a tested recovery process.

**Covers:** NFR-02, NFR-06; FR-14; Architecture AD-2, AD-7, AD-8.

### Epic 3: Enforce hosted identity and tenant isolation

Administrators can onboard users through hosted identity, assign workspace/entity roles, rotate secrets, and prove that users cannot cross isolation boundaries.

**Covers:** NFR-01, NFR-02; Architecture AD-6.

### Epic 4: Run processing reliably at pilot scale

Analysts can submit parsing, OCR, and model work asynchronously, see progress, retry safely, and retain human edits while operators monitor failures and performance.

**Covers:** NFR-03, NFR-04, NFR-05, NFR-07; Architecture AD-3, AD-8.

### Epic 5: Operate external handoffs safely

Product users can validate Jira mappings in a sandbox, dispatch approved work with idempotency, reconcile uncertain outcomes, and maintain auditable integration credentials.

**Covers:** FR-12, FR-14; Architecture AD-5.

### Epic 6: Pass the controlled pilot release gate

Compliance, Product, and Operations can validate representative sources, security, tenant isolation, recovery, performance, auditability, and approval policy before production use.

**Covers:** FR-10, FR-14, FR-15; PRD §11 release gates.

## Requirements Coverage Map

| Requirement | Phase 2 coverage |
|---|---|
| NFR-01 Access and isolation | Epics 1 and 3 |
| NFR-02 Data handling | Epics 2 and 3 |
| NFR-03 Document safety | Epic 4 |
| NFR-04 Evidence quality | Epics 4 and 6 |
| NFR-05 Operational resilience | Epics 1 and 4 |
| NFR-06 Auditability | Epics 2, 4, 5, and 6 |
| NFR-07 Performance targets | Epics 1, 4, and 6 |
| FR-10 Review and approval | Epic 6 |
| FR-12 Direct Jira Cloud creation | Epic 5 |
| FR-14 Audit history and revision comparison | Epics 2, 5, and 6 |
| FR-15 Evidence checks for AI output | Epics 4 and 6 |
| Architecture AD-2, AD-3 | Epics 2 and 4 |
| Architecture AD-5 | Epic 5 |
| Architecture AD-6, AD-7, AD-8 | Epics 1, 2, 3, 4, and 6 |

## Dependency Flow

Epic 1 establishes the deployable environment. Epics 2–4 establish production safety and reliability. Epic 5 validates external writes only after approval and isolation controls exist. Epic 6 is the final release gate and depends on evidence from all preceding epics.

## Open Decisions Before Implementation

- Hosting provider, region, and deployment runtime.
- Production relational database and object-storage choices.
- Hosted identity provider, MFA policy, and tenant model.
- Queue/worker platform and supported WSGI server version.
- Retention schedule, purge policy, RPO/RTO, and backup obligations.
- ReqAI integration boundary and Jira sandbox/project contract.
- Whether Product approval is required for assessment-report export.

## Epic 1: Deploy a reproducible pilot environment

### Story 1.1: Record the production platform contract

As a platform operator, I want the supported hosting, runtime, region, database, object storage, queue, identity, and ingress choices recorded, so that deployment work is implementable without inventing infrastructure decisions.

**Requirements:** NFR-01, NFR-05, NFR-07; Architecture AD-7.

**Acceptance Criteria:**

**Given** approved Phase 2 constraints, **when** the platform contract is completed, **then** it records hosting, region, supported runtime, data services, identity, secrets, TLS ingress, and environment boundaries.

**Given** the contract contains retention, RPO, RTO, and isolation requirements, **when** it is reviewed, **then** each has an owner, target, and verification method.

**Given** a choice is unavailable, **when** the contract is reviewed, **then** it is marked as an explicit decision or blocker rather than silently assumed.

### Story 1.2: Package and pin the production runtime

As a maintainer, I want the application and supported WSGI runtime packaged with pinned dependencies, so that staging and production run the same tested software.

**Requirements:** NFR-05, NFR-07; Architecture AD-7.

**Acceptance Criteria:**

**Given** a clean supported Python environment, **when** the package is installed, **then** all runtime dependencies resolve from declared constraints without developer-machine packages.

**Given** valid production configuration, **when** the package starts, **then** `circular_app.wsgi:app` imports and serves the documented health endpoints.

**Given** an unsupported runtime or invalid lock, **when** the build runs, **then** it fails before deployment artifacts are produced and records exact dependency versions for successful builds.

### Story 1.3: Deploy an isolated staging environment

As a platform operator, I want staging behind encrypted ingress with isolated data and credentials, so that production behavior can be validated without exposing pilot data.

**Requirements:** NFR-01, NFR-02, NFR-05; Architecture AD-6, AD-7.

**Acceptance Criteria:**

**Given** a built artifact and platform contract, **when** staging is deployed, **then** it uses approved TLS and staging-only data, identity, storage, and integration credentials.

**Given** configuration is missing or invalid, **when** initialization runs, **then** startup fails closed without default credentials or secret output.

**Given** staging is healthy, **when** probes and environment-boundary tests run, **then** the documented probe responses pass and production origins or credentials cannot cross into staging.

### Story 1.4: Verify releases and recover through rollback

As a release operator, I want every deployment artifact validated in CI with a documented rollback path, so that failed releases can be detected and safely reversed.

**Requirements:** NFR-05, NFR-07; Architecture AD-7, AD-8.

**Acceptance Criteria:**

**Given** a pull request or release candidate, **when** CI runs, **then** it executes tests, compilation, build/dependency, security, and production WSGI import checks.

**Given** a required check fails, **when** the pipeline completes, **then** release is blocked without sensitive output.

**Given** a regression or failed health check, **when** rollback runs, **then** the previous artifact and configuration return without deleting data, followed by probe, auth, audit, and representative-flow checks.

## Epic 2: Protect, retain, and recover workspace evidence

### Story 2.1: Migrate transactional workspace data safely

As a data operator, I want versioned database migrations for workspace, assessment, audit, and delivery data, so that the schema can evolve without losing traceability or reviewed decisions.

**Requirements:** FR-14, NFR-02, NFR-06; Architecture AD-2, AD-7, AD-8.

**Acceptance Criteria:**

**Given** an empty database, **when** migrations run, **then** the complete required schema and applied version are recorded.

**Given** an earlier supported schema, **when** an upgrade runs, **then** source snapshots, assessment revisions, approvals, exports, audit history, and integration attempts are preserved.

**Given** migration validation fails, **when** deployment checks run, **then** release is blocked without partially enabling the application.

### Story 2.2: Store document artifacts in protected object storage

As a workspace operator, I want original documents, parsed artifacts, and generated evidence in encrypted, access-controlled object storage, so that sensitive content is not coupled to the application host filesystem.

**Requirements:** NFR-01, NFR-02, NFR-06; Architecture AD-2, AD-6, AD-7.

**Acceptance Criteria:**

**Given** a source or derived artifact is persisted, **when** storage completes, **then** it has workspace ownership, immutable version metadata, hash, media type, and provenance.

**Given** an artifact is requested, **when** access is evaluated, **then** workspace, entity, and pinned-revision authorization is required.

**Given** storage is unavailable or access is unauthorized, **when** a request runs, **then** content is not disclosed and the item enters an explicit unavailable, denied, or retryable state without logging document text.

### Story 2.3: Apply retention and purge policies

As a workspace administrator, I want retention rules applied to source files, parsed artifacts, generated drafts, and audit records, so that lifecycle obligations are met without deleting evidence prematurely.

**Requirements:** FR-14, NFR-02, NFR-06; Architecture AD-8.

**Acceptance Criteria:**

**Given** a retention policy, **when** evaluation runs, **then** eligible artifacts are identified by type, workspace, revision, approval state, and retention timestamp.

**Given** an artifact is referenced by active work, approval, export, or unresolved integration, **when** purge runs, **then** it is retained or purge is blocked with a reason.

**Given** purge fails partway, **when** it is retried, **then** it is idempotent, reports affected items, and preserves protected evidence while auditing removal.

### Story 2.4: Back up and restore a workspace

As an operations engineer, I want scheduled backups and a tested restore procedure for transactional and document data, so that a workspace can recover within agreed objectives.

**Requirements:** NFR-02, NFR-05, NFR-06; Architecture AD-7, AD-8.

**Acceptance Criteria:**

**Given** the backup schedule, **when** a backup completes, **then** it includes database state, object metadata, artifacts, audit records, and integrity manifests.

**Given** a clean recovery environment, **when** a selected backup is restored, **then** source versions, pinned revisions, approvals, exports, and audit history are available with verified hashes and ownership.

**Given** a restore drill completes, **when** recovery is measured, **then** RTO, RPO, integrity, and operator actions are recorded and any gap blocks the pilot gate.

## Epic 3: Enforce hosted identity and tenant isolation

### Story 3.1: Authenticate users through hosted identity

As a workspace administrator, I want users to sign in through the approved hosted identity provider, so that every action has a verified, revocable identity.

**Requirements:** NFR-01, NFR-02, NFR-06; Architecture AD-6.

**Acceptance Criteria:**

**Given** a user signs in, **when** the identity token is presented, **then** issuer, audience, expiry, and required claims are validated before session creation.

**Given** a token is invalid or a user is revoked, **when** a request is made, **then** protected access is denied without revealing workspace data.

**Given** an authentication event occurs, **when** it is logged, **then** only a safe identity reference, outcome, request ID, and timestamp are recorded.

### Story 3.2: Manage workspace memberships and grants

As a workspace administrator, I want to assign roles and entity-scoped grants to authenticated users, so that each person accesses only intended workspaces and responsibilities.

**Requirements:** NFR-01, NFR-06; Architecture AD-6.

**Acceptance Criteria:**

**Given** an authenticated identity, **when** a membership changes, **then** workspace, role, grants, activation, issuer, timestamp, actor, and reason are recorded.

**Given** a user has no active membership or a membership is deactivated, **when** a resource is requested, **then** access is denied without disclosing resource existence.

**Given** a supported role is assigned, **when** permissions are evaluated, **then** analyst, Compliance, Product, and Audit capabilities follow documented rules.

### Story 3.3: Enforce isolation across application and background access

As a security administrator, I want authorization enforced across requests, artifacts, exports, and queued jobs, so that no access path bypasses tenant or scope boundaries.

**Requirements:** NFR-01, NFR-06; Architecture AD-6.

**Acceptance Criteria:**

**Given** a protected resource or job is requested, **when** authorization runs, **then** verified workspace, entity, role, and pinned revision are checked before data access.

**Given** membership or source access changes after a job or link is created, **when** it executes or is followed, **then** access is rechecked and stale or unauthorized work is blocked.

**Given** cross-workspace or cross-entity tests run against routes, object keys, exports, and jobs, **when** access is attempted, **then** it is rejected without sensitive response or telemetry content.

### Story 3.4: Manage secrets and credential rotation

As a platform operator, I want credentials stored in a managed secrets system with rotation support, so that secrets are never embedded in code, images, logs, or workspace records.

**Requirements:** NFR-01, NFR-02, NFR-06; Architecture AD-6, AD-7.

**Acceptance Criteria:**

**Given** an operation requires a secret, **when** it runs, **then** the secret is retrieved through least-privilege workload identity.

**Given** a secret is rotated, revoked, missing, or inaccessible, **when** a dependent operation runs, **then** new credentials apply or the operation fails closed without secret output.

**Given** source, artifacts, logs, telemetry, backups, and audit records are scanned, **when** leak checks run, **then** no credential value is present.

## Epic 4: Run processing reliably at pilot scale

### Story 4.1: Submit and track durable processing jobs

As an analyst, I want parsing, OCR, and model proposals to run as durable background jobs, so that long-running work does not block the web application.

**Requirements:** NFR-03, NFR-05, NFR-07; Architecture AD-3, AD-7.

**Acceptance Criteria:**

**Given** an authorized request is submitted, **when** it is accepted, **then** a durable job records workspace, pinned revisions, stage, and configuration version.

**Given** a job is queued, running, completed, or failed, **when** an authorized user views it, **then** stage, progress, safe outcome, timestamps, and next action are shown.

**Given** a worker restarts or a job lacks current access, **when** recovery or execution occurs, **then** completed stages are preserved and unauthorized or stale work is blocked.

### Story 4.2: Retry failed stages without losing reviewed work

As an analyst, I want failed stages retried safely, so that transient failures do not replace human edits or create duplicate artifacts.

**Requirements:** NFR-04, NFR-05, NFR-06; Architecture AD-3.

**Acceptance Criteria:**

**Given** a retryable failure, **when** an authorized user retries, **then** processing resumes from the failed stage and preserves completed stages, edits, approvals, and anchors.

**Given** duplicate delivery or repeated retry, **when** the worker processes it, **then** the outcome is idempotent and creates no duplicate proposal, parse result, or audit event.

**Given** retry limits are reached or configuration changes, **when** the retry begins, **then** it enters manual review or receives a new run identity with prior results preserved.

### Story 4.3: Keep parser and model processing evidence-safe

As a Compliance reviewer, I want document text treated as untrusted evidence and proposals as non-authoritative drafts, so that content cannot change permissions, approvals, or external actions.

**Requirements:** NFR-03, NFR-04, NFR-06; FR-15; Architecture AD-3, AD-6.

**Acceptance Criteria:**

**Given** a document contains system-directed instructions, **when** processing runs, **then** those instructions cannot alter authorization, snapshots, approvals, or dispatch.

**Given** a proposal is persisted, **when** validation runs, **then** it includes pinned revisions, configuration, anchors, validation state, and explicit review status.

**Given** evidence is unresolved, unavailable, unsupported, malformed, oversized, or unsafe, **when** validation runs, **then** the result remains blocked or rejected and cannot become authoritative.

### Story 4.4: Monitor processing health and performance

As an operations engineer, I want safe metrics, alerts, and performance measurements, so that pilot operators can detect failures and verify service targets.

**Requirements:** NFR-05, NFR-06, NFR-07; Architecture AD-8.

**Acceptance Criteria:**

**Given** a job or review workflow runs, **when** telemetry is emitted, **then** it records stage, duration, queue delay, outcome, retries, and safe correlation identifiers without content or credentials.

**Given** a component exceeds failure or latency thresholds, **when** monitoring evaluates it, **then** an actionable alert identifies severity, component, runbook, and correlation ID.

**Given** representative sources are processed, **when** performance is measured, **then** p50/p95 draft time, page count, scan status, retry rate, and manual-review rate are recorded.

## Epic 5: Operate external handoffs safely

### Story 5.1: Configure and validate a Jira sandbox connection

As a Product operator, I want to configure and validate a Jira sandbox connection, so that mapping and permission problems are found before issue creation.

**Requirements:** FR-12, FR-14; NFR-01, NFR-06; Architecture AD-5, AD-6.

**Acceptance Criteria:**

**Given** an operator supplies a site, project, issue type, and secret reference, **when** configuration is saved, **then** the target and permissions are validated without storing the secret value.

**Given** the target is unapproved, unavailable, or missing permissions, **when** validation runs, **then** it remains disabled with safe diagnostics and no external write.

**Given** validation succeeds, **when** status is viewed, **then** target, credential version, validation time, and enablement state are shown without secrets.

### Story 5.2: Preview and validate the Jira field mapping

As a Product operator, I want to preview the exact Jira payload for an approved story batch, so that mapping and safety errors are corrected before dispatch.

**Requirements:** FR-11, FR-12, FR-14; NFR-04, NFR-06; Architecture AD-5.

**Acceptance Criteria:**

**Given** a current eligible batch, **when** preview is requested, **then** title, description, scope, acceptance criteria, links, owner, and custom fields are rendered without issue creation.

**Given** a required field is missing, invalid, or unsupported, **when** validation runs, **then** the batch is ineligible with per-field diagnostics and no dispatch.

**Given** a value contains a spreadsheet formula marker or unsafe markup, **when** preview or export runs, **then** it is neutralized according to the safety policy and the revision/mapping snapshot is recorded.

### Story 5.3: Dispatch approved stories idempotently

As a Product operator, I want approved stories dispatched with durable creation intent, so that retries do not create duplicates or bypass approval revocation.

**Requirements:** FR-10, FR-12, FR-14, FR-15; Architecture AD-4, AD-5.

**Acceptance Criteria:**

**Given** a story is eligible, **when** dispatch is authorized, **then** intent is recorded against workspace, target, story, assessment revision, and mapping before the provider call.

**Given** approval, mapping, target, or access is revoked before claim, **when** dispatch is requested, **then** it is rejected without an external write.

**Given** a story already succeeded or a batch has a partial failure, **when** dispatch repeats, **then** existing issue references are reused and each story retains an independent outcome.

### Story 5.4: Reconcile uncertain Jira outcomes safely

As an operations operator, I want uncertain Jira writes held for reconciliation, so that ambiguous responses never cause unsafe duplicate retries.

**Requirements:** FR-12, FR-14; NFR-05, NFR-06; Architecture AD-5.

**Acceptance Criteria:**

**Given** a timeout or ambiguous response, **when** the attempt completes, **then** intent is `uncertain` and no automatic retry occurs.

**Given** an uncertain intent, **when** reconciliation checks provider evidence, **then** it records definite success, failure, or still-uncertain state with evidence.

**Given** evidence is inconclusive or revisions change, **when** dispatch is evaluated, **then** the intent stays on hold until an authorized operator resolves it with an auditable decision.

## Epic 6: Pass the controlled pilot release gate

### Story 6.1: Validate representative regulatory scenarios

As a Compliance reviewer, I want representative RBI/NPCI scenarios with expected evidence and decisions, so that the pilot proves unsupported claims cannot be approved or exported.

**Requirements:** FR-10, FR-14, FR-15; NFR-04, NFR-07; PRD §11.

**Acceptance Criteria:**

**Given** the agreed corpus and baseline fixtures, **when** end-to-end workflows run, **then** source, anchors, applicability, gaps, evidence, approvals, exports, and handoffs are recorded.

**Given** invalid citations, unavailable documents, unknown dates, conflicting facts, or inadequate evidence, **when** validation runs, **then** affected items remain blocked and cannot be approved or exported.

**Given** the scenario set completes, **when** the release checklist is generated, **then** it reports zero unsupported approved/exported claims and identifies unresolved scenarios as blockers.

### Story 6.2: Complete security, isolation, and audit acceptance

As a pilot owner, I want security, tenant-isolation, and audit controls tested as a release gate, so that the pilot cannot proceed with an unverified access or evidence risk.

**Requirements:** NFR-01, NFR-02, NFR-06; FR-14; Architecture AD-6, AD-8.

**Acceptance Criteria:**

**Given** staging and representative identities, **when** security tests run, **then** auth, grants, links, objects, exports, jobs, secrets, and cross-tenant boundaries are exercised.

**Given** an unauthorized, revoked, or cross-tenant action occurs, **when** the test completes, **then** access is denied without sensitive disclosure and a safe audit event is recorded.

**Given** a mandatory test fails, **when** release is prepared, **then** the pilot remains blocked unless an authorized owner documents exception, risk treatment, and expiry.

### Story 6.3: Verify recovery and pilot performance targets

As a pilot owner, I want measured recovery, availability, and processing performance evidence, so that release decisions are based on observed behavior.

**Requirements:** NFR-05, NFR-07; Architecture AD-7, AD-8; PRD §11.

**Acceptance Criteria:**

**Given** backup, restore, and failure-injection scenarios, **when** drills run, **then** RTO, RPO, integrity, readiness, and operator actions are recorded.

**Given** the representative corpus and pilot load, **when** performance tests run, **then** p50/p95 draft time, queue delay, errors, retries, and manual review are compared with targets.

**Given** a target is missed or a recovery step is undocumented, **when** the gate report is generated, **then** the gap has an owner, remediation plan, and blocking status unless formally accepted.

### Story 6.4: Approve and operate the controlled pilot release

As a release owner, I want a signed pilot release decision with runbooks and rollback criteria, so that production access is opened deliberately and can be safely withdrawn.

**Requirements:** FR-10, FR-14, FR-15; NFR-01, NFR-02, NFR-05, NFR-06, NFR-07; PRD §11.

**Acceptance Criteria:**

**Given** all scenario, security, audit, recovery, performance, and integration reports are complete, **when** the gate is reviewed, **then** Compliance, Product, and Operations decisions include approvers, timestamps, scope, evidence, and risks.

**Given** mandatory criteria are incomplete or failed, **when** release is prepared, **then** production remains blocked unless an authorized owner records an explicit exception and compensating control.

**Given** the pilot is approved or rolled back, **when** the runbook is executed, **then** environment, identity, retention, backup, monitoring, incident, external-write stop, and recovery actions are published and audited.
