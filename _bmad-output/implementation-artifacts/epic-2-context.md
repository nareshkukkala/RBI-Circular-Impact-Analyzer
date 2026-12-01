# Epic 2 Context: Protect, retain, and recover workspace evidence

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Move workspace evidence from an implicitly local MVP into a protected, version-aware, recoverable lifecycle: transactional state must migrate safely, document and derived artifacts must remain encrypted and access-controlled, retention and purge must preserve active or auditable evidence, and tested backups must restore a complete workspace. This protects regulatory traceability and reviewed decisions during the production pilot. Planning gap: no product brief is present; retention schedule, purge policy, RPO/RTO, backup obligations, and provider choices remain open decisions.

## Stories

- Story 2.1: Migrate transactional workspace data safely
- Story 2.2: Store document artifacts in protected object storage
- Story 2.3: Apply retention and purge policies
- Story 2.4: Back up and restore a workspace

## Requirements & Constraints

Transactional schema changes must be versioned, validated before enablement, and preserve source snapshots, assessment revisions, approvals, exports, audit history, and integration attempts. Workspace state includes ownership and revision-specific traceability; migrations must not silently discard reviewed decisions.

Original documents, parsed artifacts, indexes, model drafts, and generated evidence require configured encryption, workspace/entity-scoped access control, immutable version metadata, content hash, media type, provenance, and pinned revision identity. Storage failures and unauthorized access must disclose no content and produce explicit unavailable, denied, or retryable outcomes. Raw documents, excerpts, and PRD text must stay out of standard telemetry.

Retention and deletion must be configurable by artifact type, workspace, revision, approval state, and retention timestamp. Active work, approvals, exports, unresolved integrations, and other protected evidence block or defer purge with a recorded reason. Purge must be retryable and idempotent, report affected items, and audit removals without deleting protected history. Historical revisions remain readable while retained; expired evidence resolves to an explicit unavailable state rather than newer content.

Backups must cover relational state, object metadata and bytes, audit records, and integrity manifests. Restore verification must confirm ownership, hashes, source versions, pinned revisions, approvals, exports, and audit history. Recovery drills must record RTO, RPO, integrity results, and operator actions; a gap blocks the pilot release gate.

## Technical Decisions

- Sources owns publication snapshots, parsed artifacts, and anchor resolution; Workspace owns memberships, profiles, and baseline snapshots; Assessments owns decisions and approval transitions; Delivery owns story revisions and handoff attempts. Cross-module changes use owner commands.
- Keep workflow and audit state in a relational store and versioned document bytes in access-controlled object storage. Separate original content and provenance from parser output; reprocessing creates a new parse result while preserving prior anchor targets under retention policy.
- Pin source, profile, and baseline versions to each assessment revision. Derived artifacts retain originating workspace and entity scope, and every read or queued operation rechecks current authorization and source access.
- Keep development, test, and pilot/production data and credentials separate. Document hosting region, backup, restoration, deletion, and provider data terms before production use. Disable customer-content training by default.
- Record identifiers, stage durations, outcome codes, and necessary event metadata for pilot measurement without recording sensitive content. Retention and deletion apply to originals, parsed artifacts, indexes, drafts, and audit data.

## UX & Interaction Patterns

Workspace settings expose retention and source policies with validation results to authorized users. History and revision comparison must show exact scope, version, evidence, approval, export, and downstream impact. Historical or superseded revisions are read-only; expired links show “Evidence unavailable” with the permitted version reference and never resolve automatically to newer content. Storage, processing, and recovery-related failures should use factual states with a clear reason and permitted retry or operator action, while unauthorized deep links reveal no resource details.

## Cross-Story Dependencies

Story 2.1 establishes the transactional schema needed by artifact metadata, retention records, audit history, and restore. Story 2.2 establishes protected artifact storage and provenance used by retention and backup. Story 2.3 must respect active approvals, exports, unresolved integrations, and revision pins from the assessment and delivery workflows. Story 2.4 depends on both relational migrations and object-storage conventions, and its restore drill provides evidence for the final pilot release gate. Epic 2 also depends on Epic 1’s environment and deployment isolation, and supports Epic 3’s authorization checks and Epic 6’s recovery and audit validation.
