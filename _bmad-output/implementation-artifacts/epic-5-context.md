# Epic 5 Context: Operate external handoffs safely

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Enable authorized Product and Operations users to move approved assessment stories into Jira safely. The epic must expose mapping and permission problems before any external write, preserve approval and revision boundaries, prevent duplicate issues during retries, and provide an auditable path for resolving ambiguous provider outcomes without exposing credentials or crossing workspace boundaries.

## Stories

- Story 5.1: Configure and validate a Jira sandbox connection
- Story 5.2: Preview and validate the Jira field mapping
- Story 5.3: Dispatch approved stories idempotently
- Story 5.4: Reconcile uncertain Jira outcomes safely

## Requirements & Constraints

- Direct Jira creation is available only for an eligible approved batch with current Compliance and Product approvals, valid scope access, a validated target, and a validated field mapping.
- Configuration must capture the Jira site, canonical project, issue type, and a secret reference. Never persist or display the secret value; keep credentials scoped, revocable, server-side, and isolated by workspace/environment.
- Validation must confirm target availability and required permissions before enablement. Unapproved, unavailable, or under-permissioned targets remain disabled and produce safe, actionable diagnostics without external writes.
- Preview must show the exact per-story payload, including title, description, scope, acceptance criteria, links, owner, and custom fields. Missing, invalid, unsupported, unsafe, or formula-like values block dispatch or are neutralized under the safety policy.
- Each story needs an independent outcome and returned issue key/link. Successful stories must remain successful when other rows fail; retry must be row-level and must not recreate successful issues.
- Persist audit history for configuration changes, validation, mapping/revision snapshots, authorization, dispatch attempts, outcomes, reconciliation decisions, exports, and returned Jira references. Telemetry and diagnostics must not contain document excerpts, PRD text, or credentials.
- A material source, baseline, assessment, approval, story, mapping, target, or access change invalidates the affected handoff. Preserve prior history and external references while blocking stale dispatches and retries.
- Direct Jira enablement depends on representative contract, access, required-field, partial-failure, recovery, and duplicate-prevention tests. CSV remains an available handoff option.

## Technical Decisions

- Delivery owns story revisions, Jira mappings, creation intents, and handoff attempts; Assessments owns approval state and the eligibility check. Cross-module mutations go through owner commands.
- Keep a stable story ID across revisions. Bind every handoff to the exact story revision, assessment revision, workspace, Jira site, canonical project ID, issue type, and mapping snapshot.
- Create one durable creation intent per workspace/site/project/story before calling Jira. Under the revision guard, atomically recheck eligibility and claim the intent; the claim is the authorization cutoff for the single in-flight provider attempt.
- Serialize attempts per creation intent. Record confirmed success, definite failure, or uncertain outcome independently for each story. A timeout or ambiguous response is uncertain and must not be automatically retried.
- Reconcile uncertain intents using provider evidence or an explicitly authorized operator decision with recorded evidence. Inconclusive evidence keeps the intent on hold. A story moved to another site or project requires explicit disposition of the prior intent.
- Use stable aggregate IDs, immutable revision IDs, and integration-attempt IDs. Resolve all external IDs within verified workspace authorization; use UTC for audit instants and structured failure codes for blockers, retryable failures, and uncertain writes.

## UX & Interaction Patterns

- Place Jira mappings and integration health in workspace settings; provide validation status, target, credential version, validation time, and enablement state without secrets.
- In the Story editor or Approval and history surfaces, show the mapping preview and exact revision context before dispatch. Require a confirmation step with item counts and scope boundaries, then revalidate on submit.
- Keep assessment status separate from per-story handoff status. Handoff rows show mapping issues, known failures, success references, and uncertain outcomes; direct retry appears only for a validated mapping, current approvals, and a known retryable state.
- Use explicit text states such as confirmed success, confirmed failure, uncertain outcome, stale handoff, and reconciliation required. Keep blockers beside the action with cause, affected scope, owner where applicable, and the next valid action.
- Preserve traceability from Jira issue to story, gap, obligation, and source clause. Use accessible text labels, keyboard-operable controls, visible focus, and live announcements for important asynchronous results.

## Cross-Story Dependencies

- Story 5.1 must establish a validated, enabled target before mapping preview or dispatch can proceed; its credential reference and permission state are prerequisites for later stories.
- Story 5.2 must produce the mapping snapshot and eligibility diagnostics consumed by dispatch. Changes to mapping, issue type, target, or approved revisions require revalidation.
- Story 5.3 depends on current approvals and the validated target/mapping, and creates the durable intents whose outcomes Story 5.4 reconciles.
- Story 5.4 gates any retry after an ambiguous provider response and preserves in-flight outcomes when later revisions or access changes occur. Epic 6 consumes the resulting audit, recovery, and integration evidence for the controlled pilot release gate.
