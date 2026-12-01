# Epic 3 Context: Enforce hosted identity and tenant isolation

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Establish verified, revocable user identity and enforce workspace and entity boundaries throughout the hosted pilot. Administrators must be able to manage memberships, roles, and scoped grants; operators must be able to rotate credentials safely; and every application, artifact, export, link, and background-job path must fail closed when identity or authorization is invalid. This provides the access and audit foundation required for trustworthy multi-tenant operation.

## Stories

- Story 3.1: Authenticate users through hosted identity
- Story 3.2: Manage workspace memberships and grants
- Story 3.3: Enforce isolation across application and background access
- Story 3.4: Manage secrets and credential rotation

## Requirements & Constraints

Authentication must use the approved hosted identity provider. Before creating a session, validate token issuer, audience, expiry, and required claims. Invalid, expired, or revoked identities receive no protected data and cannot infer workspace or resource existence. Authentication events record only a safe identity reference, outcome, request ID, and timestamp; credentials and sensitive document content must not enter logs or standard telemetry.

Workspace administrators need memberships that record workspace, role, entity-scoped grants, activation state, issuer, timestamp, actor, and reason. Deactivated users and users without an active membership must be denied without resource-disclosure side channels. Permission evaluation must distinguish the supported analyst, Compliance, Product, and Audit capabilities. Approval authority remains tied to the individual reviewer identity; pilot approval requires separate Compliance and Product approvers where applicable.

Every protected command and query must carry verified workspace context and enforce applicable entity and role access. Apply the same checks to storage, search, generation, reports, exports, deep links, object keys, and queued work. Derived artifacts retain their originating workspace and included entity scopes. If membership or source access changes after a link or job is created, recheck access at use or execution time and block stale or unauthorized work. Cross-workspace and cross-entity attempts must return safe denial states without sensitive response or telemetry content.

Secrets must be retrieved through a managed secrets system using least-privilege workload identity. Rotation, revocation, missing secrets, and inaccessible secret stores must cause dependent operations to use the new credential or fail closed, without exposing secret values. Scan source, artifacts, images, logs, telemetry, backups, and audit records for credential leakage.

## Technical Decisions

- Use the modular-monolith ownership model: Workspace owns memberships, profiles, and baseline snapshots; other modules retain ownership of their records and accept cross-module changes through owner commands.
- Treat authorization as an application invariant, not a route-only concern. Provider adapters act only on authorized application requests, and all externally supplied identifiers resolve through workspace authorization.
- Preserve the distinction between stable aggregate IDs, immutable version IDs, and integration-attempt IDs. Audit instants use UTC; failures use structured denial, retryable, or uncertain outcome codes.
- Encrypt data in transit and at rest. Keep scoped, revocable external credentials server-side. Separate development, test, and pilot/production data and credentials, with environment isolation supplied by the deployment foundation.
- Keep sensitive provenance and review history under workspace permissions. Telemetry may contain identifiers, outcome codes, correlation data, and timing needed for pilot measurement, but not raw documents, excerpts, PRD text, or credentials.

## UX & Interaction Patterns

Workspace settings are the administrative surface for permitted entities, roles, access controls, and health/validation results. The interface must show the current authorized entity and product scope and preserve precise revision context. Role defaults may guide entry, but permissions determine available records and actions.

Unauthorized deep links and empty results use generic unavailability or no-match states with a permitted next action; they must not reveal entity, source, story, or resource details. Scope switches preserve a focused item only while it remains authorized. Use factual cause-and-action language for denial, stale access, and blocked work. Follow the responsive web experience and WCAG 2.2 AA interaction baseline, including keyboard access, visible focus, labeled states, and text announcements for important scope or access changes.

## Cross-Story Dependencies

Story 3.1 establishes the verified identity used by membership and authorization decisions. Story 3.2 supplies the active workspace, role, and entity-grant state consumed by Story 3.3; membership changes must invalidate or affect later requests and job execution. Story 3.4 provides the credential boundary required by hosted identity integration and later external-provider operations.

Epic 1 supplies environment and deployment separation. Epic 2 supplies workspace-owned artifact metadata and protected storage whose reads must enforce Epic 3 authorization. Epic 4 must recheck current authorization when workers execute durable jobs. Epic 5 depends on server-side, scoped, revocable credentials and authorized handoff requests. Epic 6 consumes the permissions, isolation, audit, and credential-leak evidence as part of the controlled pilot release gate.
