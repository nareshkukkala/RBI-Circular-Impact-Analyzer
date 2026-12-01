# Epic 1 Context: Deploy a reproducible pilot environment

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Give operators a repeatable, isolated, TLS-protected staging and production deployment for the analyzer, with pinned runtime dependencies, health-gated startup, CI validation, rollback, and runbooks. This establishes a safe operating boundary for the later data, identity, processing, integration, and pilot-release work.

## Stories

- Story 1.1: Record the production platform contract
- Story 1.2: Package and pin the production runtime
- Story 1.3: Deploy an isolated staging environment
- Story 1.4: Verify releases and recover through rollback

## Requirements & Constraints

- The deployment must separate development, test, staging, and production data and credentials.
- Production must use encrypted transport and must not expose the development `wsgiref` server as an edge.
- Invalid runtime configuration must fail closed without generating or printing credentials.
- Health and readiness checks must reflect process availability and required data-service/schema availability.
- Operational telemetry must exclude document text, PRD content, passwords, provider tokens, and request bodies.
- Pilot performance and processing targets must be measured under recorded benchmark conditions; failures block release or require explicit risk acceptance.
- Release and rollback must preserve transactional workflow state, source revisions, approvals, audit history, and external-write safety.

## Technical Decisions

- Use the hexagonal modular-monolith boundary already established by the project; deployment adapters must not bypass application authorization or owner-module commands.
- Keep interactive web requests separate from recoverable processing workers and configure each environment independently.
- Use a supported, pinned WSGI runtime behind an approved TLS ingress or managed reverse proxy.
- Keep health endpoints unauthenticated but limited to safe status responses; readiness must fail closed when required runtime state is unavailable.
- Treat deployment artifacts, configuration, and credentials as versioned operational inputs; rollback restores a known-good application/configuration pair without deleting workspace data.
- Record safe identifiers, stage durations, outcomes, and correlation IDs in telemetry while keeping customer content out of standard logs.

## UX & Interaction Patterns

- Operator-facing failure states must identify the affected stage, safe failure code, next valid action, and correlation ID.
- Readiness, deployment, rollback, and incident states must be visible as status—not only as color—and must preserve accessible focus and reading order.

## Cross-Story Dependencies

- Story 1.1 establishes the platform contract used by Stories 1.2–1.4.
- Story 1.2 supplies the reproducible artifact used by Stories 1.3–1.4.
- Story 1.3 supplies the isolated staging environment used by Story 1.4 and later pilot gates.
- Phase 2 Epics 2–6 depend on this epic's deployment boundary but remain separately reviewable.
