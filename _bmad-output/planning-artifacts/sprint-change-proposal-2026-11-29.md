# Sprint Change Proposal — UX Strategy Alignment

The strategy correction and UX handoff are applied. This proposal records implementation impact.

## 1. Issue summary

The strategy arrived after sprint tracking. Reconciling it with PRD §§3, 6–7 and 10–13 surfaced assumptions about device notifications, evidence review, Jira delivery and ReqAI visual reuse. The tracker shows six epics and 22 stories in backlog. This is a planning reconciliation.

## 2. Impact analysis

| Artifact | Impact |
|---|---|
| UX strategy | Correct scope and revision behavior, separate analysis from approval, and clarify handoff states |
| PRD | FR-01–FR-15 support the revised design. PRD §13 still leaves report Product approval open |
| Epics | Stories 1.3, 2.1–2.3, 3.3–3.5, 4.1–4.4 and 5.1–5.5 gain a UX reference. Stories 6.1–6.2 retain gated P1 |
| Architecture | Use AD-2–AD-6 for pinned evidence, recoverable proposals, scoped approvals, uncertain writes and access |
| Testing and telemetry | Exercise PRD §10 cases with labeled fixtures and collect event metadata only |
| Sprint tracking | Existing story IDs, priorities and backlog states accommodate the correction |

## 3. Recommended approach

Apply a direct UX adjustment in the existing epics. The tracker identifies no completed work to roll back. Existing MVP priorities support the revised design. Documentation effort is low and interaction refinement is moderate. Approval, stale revisions and evidence semantics carry the highest design risk. Delivery timing depends on pilot review and team sizing.

## 4. Detailed changes

| Surface | Before | After | Why |
|---|---|---|---|
| Source review | Ten-second verification and heatmap phrased as expected results | Treat both as research hypotheses. Show pinned evidence and measure recall with the expert benchmark | Separate usability goals from quality gates |
| Gap matrix | Planning-only and incomplete evidence shared the same outcome | A planning document may establish coverage. Accepted implementation evidence verifies implementation. Material uncertainty blocks the affected scope | Preserve independent evidence states |
| Approval | Opening flagged material enabled approval | Confirm material claims against cited evidence and record scope, rationale and revision. Opening the item is an interaction | Make the action reflect reviewer authority |
| Handoff | CSV and direct Jira features appeared together | P0 CSV validation, separate assessment report, and P1 issue creation with held uncertain outcomes | Respect release and policy gates |
| Platform | ReqAI tokens, device restrictions and notifications implied commitments | Portable visual design and responsive web assumption. Validate ReqAI and device needs | Keep integration and delivery assumptions visible |

## 5. Implementation handoff

This is a minor planning correction. UX maintains the contract and prototype. Product and Compliance resolve the report policy and blocker criteria. Engineering applies the contract during story refinement. QA tests broken anchors, real citations that fail to support a claim, mixed scopes, stale approvals, CSV mapping and P1 uncertain outcomes.

Success means that reviewers can identify evidence and its revision, understand blockers by scope, distinguish coverage from implementation, and recognize which approval permits each handoff. Verify keyboard, screen-reader, zoom and contrast behavior on the implemented UI.

[Visual design](ux-designs/ux-RBI%20Circular%20Impact%20Analyzer-2026-11-29/DESIGN.md) · [Experience specification](ux-designs/ux-RBI%20Circular%20Impact%20Analyzer-2026-11-29/EXPERIENCE.md)
