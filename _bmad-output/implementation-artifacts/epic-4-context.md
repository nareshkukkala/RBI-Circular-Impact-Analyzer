# Epic 4 Context: Run processing reliably at pilot scale

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Enable analysts to submit parsing, OCR, and model-proposal work without blocking the web application, while giving operators reliable recovery and safe operational visibility. Processing must preserve pinned evidence, completed stages, human edits, and audit history across worker restarts and transient failures; generated output remains a reviewable draft and cannot gain authority through automation. The pilot must expose actionable progress, failure states, and measured performance without leaking document content or credentials.

## Stories

- Story 4.1: Submit and track durable processing jobs
- Story 4.2: Retry failed stages without losing reviewed work
- Story 4.3: Keep parser and model processing evidence-safe
- Story 4.4: Monitor processing health and performance

## Requirements & Constraints

- Long-running parsing, OCR, and model work runs asynchronously in durable stages; the web request must remain responsive.
- A job records workspace context, pinned source/profile/baseline revisions, stage, run configuration, configuration version, progress, timestamps, and safe outcome. Authorized users can see the current stage, next action, and failure state.
- Recovery preserves completed stages and reviewed edits. Retries resume the failed stage, are idempotent, and do not duplicate parse results, proposals, or audit events. Retry exhaustion or configuration changes require manual review or a new run identity with prior results preserved.
- Current workspace, entity, role, source, and revision authorization is rechecked before queued work executes or derived results are served. Stale or unauthorized work is blocked without disclosing data.
- Uploaded and retrieved text is untrusted input. File/type/size and publisher-boundary safeguards apply; document instructions cannot alter authorization, snapshots, approvals, or external actions.
- Proposals are non-authoritative and must carry pinned revisions, parser/model/template versions where applicable, anchors, validation state, and explicit review status. Invalid, missing, conflicting, unsafe, oversized, or unresolved evidence remains blocked or in review.
- Telemetry records safe identifiers, stage, queue delay, duration, outcome, retry count, and correlation data, but never raw documents, excerpts, PRD text, credentials, or sensitive content.
- Pilot measurement targets a first draft within five minutes at p95 for supported text-based circulars up to 30 pages against baselines up to 150 pages. Longer or scanned documents show progress and identify pages needing manual review; targets remain subject to measurement.

## Technical Decisions

- Use the hexagonal modular-monolith pattern: web requests and background workers call shared application commands and module contracts; provider integrations sit behind parser, model, storage, and publisher ports.
- Queue durable processing stages keyed by workspace, pinned inputs, stage, and run configuration. Persist progress and outcomes in transactional workflow state; keep versioned document bytes and derived artifacts in access-controlled object storage.
- Workers append immutable proposal versions against an input revision and expected reviewed-content version. Applying a proposal requires an authorized review command and reviewed-content version guard; a resolvable anchor still requires Compliance confirmation of its material meaning.
- Use structured failure codes for retryable failures, review blockers, and stale/unauthorized work. Validate output shape and anchor resolution before review, and commit state changes with their audit events transactionally.
- Keep processing and interactive requests separately configurable so worker failures do not block review. Preserve provenance and apply retention/deletion policy to originals, parsed artifacts, indexes, drafts, and audit data.

## UX & Interaction Patterns

- Show durable stage progress, queue/running/completed/failed state, safe outcome, timestamps, failed pages, and the next valid action. Do not imply completion from a transient request response.
- Retry is offered at the failed stage and visibly preserves pinned artifacts, completed stages, reviewed edits, approvals, and history. Manual-review and blocked states explain the reason and valid next action.
- Keep generated proposals visually distinct from reviewed content: use the Proposed label and proposal styling; use explicit amber blocker states for unresolved evidence and red actionable failure states. Pair every status color or icon with text.
- Keep scope, revision, source, baseline, provenance, and evidence links visible in the review flow. Historical or expired evidence is read-only or explicitly unavailable, never silently resolved to newer content.
- Announce important asynchronous results, errors, and scope changes through accessible live regions without announcing every processing tick. Preserve keyboard access, visible focus, text equivalents, and the same authorized actions at constrained widths.

## Cross-Story Dependencies

- Story 4.1 establishes the durable job and stage model used by retry, evidence validation, and monitoring.
- Story 4.2 depends on durable stage identity and reviewed-content guards from Story 4.1; Story 4.3 depends on pinned inputs, proposal versioning, and authorization checks from the processing foundation.
- Processing relies on Epic 1’s deployable worker/runtime and environment isolation, Epic 2’s protected artifact and retention controls, and Epic 3’s hosted identity and tenant-isolation checks.
- Story 4.4 consumes job lifecycle and failure data from Stories 4.1–4.3 and supplies performance and reliability evidence to Epic 6’s controlled pilot release gate.
