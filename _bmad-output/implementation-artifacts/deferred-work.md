
- source_spec: `_bmad-output/implementation-artifacts/spec-1-1-register-an-official-circular.md`
  summary: Validate configured custom Jira required-field mappings against a partner Jira project.
  evidence: Local preview now validates `RBI_JIRA_FIELD_MAPPING` and emits mapped custom fields; a real Jira test project is still required to confirm field types and permissions.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-1-register-an-official-circular.md`
  summary: Validate the substantive HTML heuristic against representative RBI and NPCI pages.
  evidence: The parser now excludes navigation/boilerplate and labels navigation-only pages `Needs manual inspection`; representative live publisher pages are still required to calibrate the threshold.
- source_spec: none
  summary: Add CI, packaging, migrations, backup/restore, and production retention operations.
  evidence: This is independently shippable operational infrastructure; the current slice is limited to the runtime entrypoint, validated configuration, health checks, and telemetry foundations.
- source_spec: none
  summary: Add hosted identity, secrets management, object storage, and tenant-isolation infrastructure.
  evidence: These require deployment-provider and partner-data decisions that are not settled by the local MVP; they must be designed and verified as a separate production platform slice.
- source_spec: `_bmad-output/implementation-artifacts/spec-production-runtime-hardening.md`
  summary: Package and pin the supported WSGI server with CI/deployment artifacts.
  evidence: The runtime documents Gunicorn as an example but this slice intentionally excludes packaging and CI; a reproducible deployment manifest is still required.
- source_spec: `_bmad-output/implementation-artifacts/spec-production-runtime-hardening.md`
  summary: Add schema migrations, backup/restore drills, purge execution, and disaster-recovery controls.
  evidence: Readiness now rejects missing or incomplete SQLite state, but lifecycle and recovery operations were explicitly split from this runtime slice.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-1-record-the-production-platform-contract.md`
  summary: Define hosted-identity membership mapping, session/logout behavior, role claims, and deprovisioning.
  evidence: Story 1.1 records the hosted OIDC boundary and provider/policy gap; identity behavior belongs to Epic 3.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-1-record-the-production-platform-contract.md`
  summary: Define queue retry/backoff, visibility, dead-letter replay, poison-message handling, concurrency, and run identities.
  evidence: Story 1.1 records the managed queue/worker boundary; durable processing behavior belongs to Epic 4.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-1-record-the-production-platform-contract.md`
  summary: Define rollback compatibility across migrations, queued jobs, and object schemas.
  evidence: The current story defines application/configuration rollback gates; migration and processing compatibility belong to Epics 2 and 4.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-1-record-the-production-platform-contract.md`
  summary: Define detailed backup cadence, data-class RPO/RTO coverage, retention durations, legal holds, and partial-purge rules.
  evidence: The contract records pilot recovery targets and explicit retention gates; detailed lifecycle and recovery policy belongs to Epic 2.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-1-record-the-production-platform-contract.md`
  summary: Define final telemetry thresholds, alert routing, escalation, and runbook links.
  evidence: Story 1.1 records safe telemetry fields and operational ownership; measurable monitoring behavior belongs to Epic 4 and the Epic 6 release gate.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-2-package-and-pin-the-production-runtime.md`
  summary: Verify fresh package-index downloads and release artifact availability from the production lock in a release environment.
  evidence: The runtime lock is hash-enforced and the documented install command performs the check; live download verification is intentionally deferred to Story 1.4 so the unit suite remains offline and deterministic.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-3-deploy-an-isolated-staging-environment.md`
  summary: Migrate the application data adapter and readiness path from per-task SQLite to the provisioned managed PostgreSQL service.
  evidence: The current MVP runtime owns SQLite through `RuntimeConfig` and `Store`; the staging template provisions encrypted private PostgreSQL but deliberately keeps this migration in Epic 2 to avoid claiming shared transactional state before schema/migration work exists.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-3-deploy-an-isolated-staging-environment.md`
  summary: Connect hosted Cognito/OIDC authentication and revocation behavior to the application and ALB.
  evidence: The staging boundary provisions a staging-only Cognito user pool and secret reference, while identity-to-account mapping and hosted-session behavior are Epic 3 work; current WSGI auth remains named-account based.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-3-deploy-an-isolated-staging-environment.md`
  summary: Execute the AWS change set and capture live certificate, hosted-zone, IAM, endpoint, probe, and cross-environment denial evidence.
  evidence: This workspace has no AWS CLI credentials and the frozen story forbids applying infrastructure; the runbook and offline preflight are committed for an authorized operator and Story 1.4 release evidence.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-3-deploy-an-isolated-staging-environment.md`
  summary: Add release-time secret-scanning and live boundary validation for arbitrary secret literals and provider-owned resources.
  evidence: Offline validation rejects known secret markers and enforces structural references, but cannot prove that an arbitrary high-entropy literal or a certificate/hosted-zone ARN belongs to staging without the live account and security tooling.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-4-verify-releases-and-recover-through-rollback.md`
  summary: Authenticate rollback-pair provenance against a trusted release-history or signed evidence store.
  evidence: The offline validator proves the external parameter-file digest, immutable image format, account/region alignment, and non-execution contract, but cannot prove that an operator-supplied pair and digest were approved without a trusted provider-backed evidence source.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-4-verify-releases-and-recover-through-rollback.md`
  summary: Execute a live staging rollback rehearsal with provider change-set inspection and probe/auth/audit/representative-flow evidence.
  evidence: The story adds the non-executing validator, change-set rejection procedure, and checked-in synthetic contracts; live AWS credentials, data, and staging traffic are intentionally unavailable in this workspace and remain release-owner evidence.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-4-verify-releases-and-recover-through-rollback.md`
  summary: Add release-time secret scanning for arbitrary high-entropy values in external rollback parameter documents.
  evidence: The validator allowlists CloudFormation parameter names, requires scalar values, rejects newline injection, and rejects sensitive key names, but arbitrary secret literals still require a dedicated release security scanner and provider-side review.
- source_spec: `_bmad-output/implementation-artifacts/spec-2-1-migrate-transactional-workspace-data-safely.md`
  summary: Execute the managed AWS PostgreSQL migration, backup/restore rehearsal, and provider-native constraint drift audit.
  evidence: Local SQLite transfer, CI PostgreSQL 16 integration, readiness checks, and the operator runbook are complete; authorized AWS credentials and provider-owned backup/restore evidence are required before the controlled pilot.
- source_spec: `_bmad-output/implementation-artifacts/spec-3-1-authenticate-users-through-hosted-identity.md`
  summary: Prove live Cognito login, MFA, shared durable revocation across staging tasks, and production identity-boundary evidence.
  evidence: The provider-neutral verifier, exact template pool/client bindings, fail-closed denylist behavior, and synthetic tests are complete; live multi-task evidence requires authorized staging resources and a shared durable operator-managed revocation store.
- source_spec: `_bmad-output/implementation-artifacts/spec-3-1-authenticate-users-through-hosted-identity.md`
  summary: Remove unused staging application/database secret materialization after the managed credential-rotation boundary is implemented.
  evidence: Story 3.4 removes the unused staging application/database secret materialization and adds managed rotation contracts. Live provider-side rotation and production binding evidence remain operator-owned.
- source_spec: `_bmad-output/implementation-artifacts/spec-3-3-enforce-isolation-across-application-and-background-access.md`
  summary: Bind background authorization-envelope issuance to an authenticated durable job submitter and worker boundary.
  evidence: Story 3.3 adds a non-durable envelope that revalidates current membership and explicitly defers durable queue/worker execution to Epic 4; the future queue must prevent callers from substituting an identity or operation in an unsigned envelope.
- source_spec: `_bmad-output/implementation-artifacts/spec-5-3-dispatch-approved-stories-idempotently.md`
  summary: Reconcile a claimed Jira attempt left without an outcome after a process crash or provider timeout.
  evidence: Story 5.3 serializes and holds an in-flight claim, while the approved scope assigns uncertain-outcome reconciliation to Story 5.4; an operator reconciliation command is still required for outcome-less attempts.
- source_spec: `_bmad-output/implementation-artifacts/spec-5-3-dispatch-approved-stories-idempotently.md`
  summary: Surface durable dispatch outcomes in assessment history and route the new records into the Story 5.4 reconciliation UI.
  evidence: Story 5.3 returns an immediate per-story result page and persists immutable outcome rows; the existing assessment `jira` history is the legacy path and Story 5.4 owns reconciliation of the new durable records.
- source_spec: `_bmad-output/implementation-artifacts/spec-6-1-validate-representative-regulatory-scenarios.md`
  summary: Execute the authorized representative RBI/NPCI corpus, including live scans, tables, annexures, conflicting facts, and design-partner historical assessments.
  evidence: Local fixtures validate the manifest, traceability, abstention, redaction, persistence, and fail-closed contract; authorized regulatory documents and partner replay inputs are not present in this workspace.
- source_spec: `_bmad-output/implementation-artifacts/spec-6-1-validate-representative-regulatory-scenarios.md`
  summary: Rehearse PostgreSQL scenario persistence and immutable-trigger behavior against the managed pilot database.
  evidence: The PostgreSQL migration and transfer definitions are present and local SQLite coverage passes, but the configured PostgreSQL integration URL is unavailable in this run.
- source_spec: `_bmad-output/implementation-artifacts/spec-6-2-complete-security-isolation-and-audit-acceptance.md`
  summary: Execute the security matrix against hosted identities and provider-backed staging resources, including live revocation, object, queue, secret, and cross-tenant denial evidence.
  evidence: The deterministic local matrix, immutable evidence records, provider-evidence labelling, and release projection are covered locally; live OIDC/AWS provider execution requires authorized staging credentials and operator-owned cleanup.
- source_spec: `_bmad-output/implementation-artifacts/spec-6-2-complete-security-isolation-and-audit-acceptance.md`
  summary: Bind provider-evidence signatures to a trusted staging key and verify the signed payload cryptographically.
  evidence: This story validates the bounded provider envelope shape, preserves its evidence identity, and labels it as provider-backed; the trusted key, signing protocol, and provider payload contract require an approved staging integration decision.
- source_spec: `_bmad-output/implementation-artifacts/spec-6-2-complete-security-isolation-and-audit-acceptance.md`
  summary: Define and enforce a maximum age policy for security evidence timestamps.
  evidence: Timestamps are normalized and bounded, but no approved freshness window or clock-skew policy exists; release policy must establish the window before stale-evidence blocking is enabled.
- source_spec: `_bmad-output/implementation-artifacts/spec-6-3-verify-recovery-and-pilot-performance-targets.md`
  summary: Execute recovery failure-injection drills and representative pilot load against managed staging providers.
  evidence: Local recovery/readiness fixtures, processing metrics, target comparisons, and explicit local/provider labels are covered; managed PostgreSQL/object-store/AWS execution and operator cleanup require authorized staging access.
- source_spec: `_bmad-output/implementation-artifacts/spec-6-3-verify-recovery-and-pilot-performance-targets.md`
  summary: Bind recovery/performance provider evidence signatures to a trusted staging key and verify signed payloads cryptographically.
  evidence: Provider evidence envelopes validate bounded identity, issued time, and signature shape; the trusted key and provider payload contract remain an external integration decision.
