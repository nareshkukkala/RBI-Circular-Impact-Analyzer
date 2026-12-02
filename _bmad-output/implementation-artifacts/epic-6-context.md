# Epic 6 Context: Pass the controlled pilot release gate

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Provide a final, evidence-based release gate for opening the controlled production pilot. Compliance, Product, and Operations must be able to validate representative regulatory workflows, security and tenant isolation, recovery, performance, auditability, and approval policy; unresolved or unsupported risks keep the pilot blocked unless an authorized owner records an explicit exception and compensating control. No standalone product brief was found; this context uses the phase-2 epics, PRD, architecture, and UX specifications.

## Stories

- Story 6.1: Validate representative regulatory scenarios
- Story 6.2: Complete security, isolation, and audit acceptance
- Story 6.3: Verify recovery and pilot performance targets
- Story 6.4: Approve and operate the controlled pilot release

## Requirements & Constraints

- Run an agreed representative corpus covering supported RBI/NPCI scenarios, negative applicability, amendments, phased or unknown dates, scans, tables, missing annexures, conflicting facts, invalid citations, unavailable documents, and inadequate evidence.
- Record end-to-end evidence for source versions, anchors, applicability, gaps, approvals, exports, and handoffs. The gate must demonstrate zero unsupported regulatory claims approved or exported; unresolved scenarios remain blockers.
- Exercise authentication, role and entity grants, deep links, artifacts, reports, exports, queued jobs, secrets, and cross-workspace/entity boundaries. Unauthorized, revoked, or cross-tenant actions must fail without sensitive disclosure and produce safe audit evidence.
- Measure backup/restore and failure-injection drills, including RTO, RPO, integrity, readiness, and operator actions. Measure pilot processing with p50/p95 draft time, queue delay, errors, retries, and manual-review rate against agreed targets.
- The release report must expose numerator/denominator and sample size for measured rates, identify owners and remediation for gaps, and keep mandatory failures blocking unless formally accepted with expiry and risk treatment.
- A release decision requires named Compliance, Product, and Operations approvers, timestamps, exact scope, evidence, risks, and an auditable decision. Production access, rollback, external-write stop, incident, retention, backup, monitoring, and recovery actions need published runbooks.

## Technical Decisions

- Keep the hexagonal modular-monolith boundaries: Sources owns immutable source and parse evidence; Workspace owns memberships and profiles; Assessments owns scope revisions, evidence, approvals, and eligibility; Delivery owns story revisions and handoff attempts. Reports and release projections have no write authority.
- Pin source, profile, and baseline versions for every assessment revision. Preserve immutable anchors, excerpts or hashes, revision-specific approvals, and audit events; material changes invalidate only affected scope approvals and downstream handoffs.
- Treat document content and model output as untrusted. Validate output shape and anchor resolution, require human confirmation of material claims, and keep missing or conflicting evidence in an explicit review/blocker state.
- Enforce workspace/entity/role authorization on every command, query, artifact, export, link, and queued job. Recheck access and source evidence at execution time; expired evidence becomes unavailable rather than resolving to newer content.
- Keep operational telemetry content-safe: record identifiers, stage durations, outcomes, retries, and correlation metadata, while excluding raw documents, excerpts, PRD text, and credentials. Apply configured retention to originals, derived artifacts, indexes, drafts, and audit data.

## UX & Interaction Patterns

- Present the gate as a readable release checklist and report with exact scope, revision, evidence, blockers, owners, next actions, and decision status. Keep independently eligible scopes actionable while blocked scopes remain unavailable.
- Distinguish proposed, reviewed, approved, verified, exported, failed, and uncertain states with visible text labels; never rely on color alone. Show historical or superseded revisions as read-only with their original evidence.
- Approval and release actions require a confirmation step showing item counts and scope boundaries, then revalidate the current revision and permissions on submit. Show named approvers, roles, rationale, and timestamps in history.
- For failures, expose the affected test, stage, or scope, safe diagnostics, correlation ID, and next valid action. Keep uncertain external outcomes on hold until reconciliation; do not offer unsafe retries.
- Preserve keyboard access, visible focus, semantic structure, accessible matrix views, text equivalents for diffs/highlights, live announcements for important async results, and WCAG 2.2 AA behavior across responsive layouts.

## Cross-Story Dependencies

- Epic 6 depends on deployable staging and rollback evidence from Epic 1, protected data and restore drills from Epic 2, hosted identity and isolation controls from Epic 3, durable processing and telemetry from Epic 4, and validated handoff/mapping outcomes from Epic 5.
- Story 6.1 supplies representative scenario and evidence results to the release decision in Story 6.4; Story 6.2 supplies security, isolation, and audit acceptance; Story 6.3 supplies recovery and performance acceptance.
- Story 6.4 is the final authorization point: incomplete or failed mandatory evidence blocks production access, and any exception must be explicit, owned, time-bounded, risk-treated, and auditable.
