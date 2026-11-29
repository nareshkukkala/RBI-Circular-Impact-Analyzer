---
name: RBI Circular Impact Analyzer
status: draft
updated: 2026-11-29
sources:
  - "../../prds/prd-RBI Circular Impact Analyzer-2026-11-28/prd.md"
  - "../../prds/prd-RBI Circular Impact Analyzer-2026-11-28/RBI Circular Impact Analyzer — UX Strategy.md"
  - "../../epics.md"
  - "../../architecture/architecture-RBI Circular Impact Analyzer-2026-11-29/ARCHITECTURE-SPINE.md"
---

# RBI Circular Impact Analyzer — Experience Spine

## Foundation

A desktop-first responsive web workspace for assessing selected RBI and NPCI circulars. [ASSUMPTION] Responsive layouts use the same authorized actions and review gates as the wide layout. The workspace can start with document-backed baselines. ReqAI baseline selection is conditional on verified integration readiness. [DESIGN.md](DESIGN.md) defines the visual language. The two spines govern the handoff when a mock differs.

Show the current entity and product scope, assessment revision, source version, and baseline version where pinned. Keep a read-only historical revision visibly distinct from the working copy. Use exact artifact and version references for citations and expose source, profile, and baseline provenance without making the reviewer navigate away from the claim.

## Information Architecture

The register and workspace settings sit at workspace level. Source review, Gap matrix, Story editor, and Approval and history are tabs within one assessment. Deep links preserve authorized scope and version. Role defaults guide entry while permissions govern which records and actions are available.

| Surface | Entry and purpose | Primary action | Coverage |
|---|---|---|---|
| Assessment register | Workspace landing. Find assigned or available assessments by issuer, reference, entity, product, owner, assessment state, gap status, or deadline. Show blocked scopes, upcoming obligations and incomplete exports. | Start assessment or open a work item. | Story 4.3 / FR-13 |
| Source review | Assessment. Review the original artifact, extracted text, obligations, dates and dependencies. | Open citation, edit, split, merge, or reject a proposal. | Stories 1.1–2.3 / FR-01–04, FR-15 |
| Gap matrix | Assessment. Inspect applicability reasoning, baseline coverage and implementation evidence. | Inspect a gap in focus view, edit mapping or review evidence if authorized. | Stories 3.1–3.5 / FR-05–08 |
| Story editor | Assessment. Compare proposed story fields with approved obligations and gaps. An authorized read-only deep link exposes criteria and permitted evidence to Engineering and QA. | Edit a draft or preview approved CSV with its field mapping. | Stories 5.1–5.4, 6.1–6.2 / FR-09, FR-11–12, FR-15 |
| Approval and history | Assessment. See assigned review, scoped blockers, prior decisions, and export or Jira events. | Review the exact decision scope, approve or return, compare revisions, or export an eligible report. | Stories 4.1–4.4, 5.2–5.4 / FR-10–11, FR-14–15 |
| Workspace settings | Workspace. Configure permitted entities, roles, profile facts, baseline inventory, source policies, retention, Jira mappings and health. | Save authorized configuration and see validation results. | Stories 1.1, 3.1–3.2, 5.4, 6.1 / §7 |

## Voice and Tone

Use the PRD's state labels and factual cause and action copy. Name the person and revision for signed decisions. Announce action results in text.

| Context | Example copy |
|---|---|
| AI applicability | “Proposed: Applicable. Based on the recorded role in profile v4 and source clause 3.1.” |
| Invalid anchor | “Citation unavailable in this source version. Correct the anchor or reject the proposal.” |
| Scoped approval blocker | “The missing annexure could change this scope’s decision. Add the annexure or record evidence that it falls outside the approved scope.” |
| Unknown date | “Date unknown. The source defines a relative deadline, and the trigger is missing.” |
| Stale handoff | “Reapproval required. The approval covers an earlier revision.” |
| Uncertain Jira write | “Jira did not confirm the outcome. Reconcile the attempt before retrying.” |

## Component Patterns

| Component | Required behavior |
|---|---|
| Source anchor and excerpt | Open the exact original artifact or pinned parse result at its location. Give the original and extracted text accessible labels. Expose missing, stale, mismatched and expired states. Never resolve a historical link to newer content automatically. |
| Obligation card | Show actor, action or prohibition, conditions, exceptions, dates and citations as distinct fields. Separate generated proposals from reviewed content. Edits, splits, merges and rejection retain history. |
| Dependency and blocker list | Show what is missing, which scope it affects, why it could change the decision, owner if assigned, and valid next action. Expose a referenced annexure, unreadable page, unknown trigger or missing profile fact directly. |
| Scope switcher and revision pin | Show current entity and product plus precise revision context. Preserve an authorized focused item if valid after navigation. Keep unsaved edits visible on conflict and require an explicit resolution before changing scope. |
| Gap matrix and focus view | Show obligation, applicability, profile facts, feature or process, baseline excerpt, coverage, implementation evidence, owner and next action. One obligation can link to multiple features and vice versa. Present each status with a label and a distinct channel. |
| Date and provenance labels | Distinguish regulatory or scheme dates, internal targets, relative rules and unknowns. Show rule and trigger for derived dates. Story fields identify approved obligation, human product decision or AI proposal. Present unsupported regulatory claims inline and at the approval gate. |
| Approval summary and diff | Show exact scopes, revisions, evidence, due dates, exclusions and blocker disposition before signature. Show changes and affected downstream records. Preserve named approver, role, decision, timestamp, rationale and revision. |
| Handoff row | Keep per-story status apart from assessment status. Show updated mapping issues, known failures, success references and uncertain outcomes. Offer direct retry only where current approvals, validated mappings and a known retryable state permit it. |

Use {colors.accent} for primary actions and signed approval accents, {colors.warning} for material review attention, {colors.danger} for actionable failures, {colors.success} for verified implementation and {colors.muted} for neutral provenance. Tokens supplement text. Use {colors.focus} for visible focus and {spacing.4} for control grouping.

## State Patterns

| Channel or state | Treatment and transition |
|---|---|
| Assessment | Use Draft, In Compliance review, Returned, Compliance approved, In Product review, Product approved and Superseded. Show scoped approvals individually so a signed scope never implies another scope is signed. |
| Applicability | Use Applicable, Conditionally applicable, Not applicable and Needs review. Prefix generated values with Proposed. Keep supporting facts, rationale and citation visible. Conditional and excluded cases require explicit Compliance disposition. |
| Gap classification | Use Covered in baseline, Partially covered, Missing from baseline, Conflicts with baseline, Insufficient evidence and Not applicable. Show the evidence or documented reason for absence. |
| Implementation evidence | Use Unverified, Evidence under review and Verified. A baseline match or completed ticket leaves implementation unverified until an evidence reviewer accepts eligible evidence. |
| Working draft | Distinguish editing, saving, saved and unsaved error. A failed save keeps the visible edit available to copy or retry while the form is open. A concurrent revision triggers comparison and explicit resolution. |
| Source processing | Show durable stage progress and identified failed pages. Keep completed stages and reviewed edits visible. Retry the failed stage and preserve the pinned artifact and history. |
| Blocked scope | Keep a readable blocker explanation beside the action. The action is unavailable for affected scope. Independently eligible scope remains actionable with recorded rationale. |
| Historical or superseded revision | Render read-only with original approved scope and evidence. If a retained link has expired, show “Evidence unavailable” with the version reference where permitted. |
| Handoff | P0 CSV requires current Product approval and validated field mapping. P1 direct Jira additionally requires integration enablement. Display confirmed success, confirmed failure, or uncertain outcome per story. If a revision changes after dispatch, keep the in-flight outcome visible and flag the affected story for review. Block new dispatch or retries on stale approval. |
| Empty or unauthorized | Show an empty or no-matches state with a permitted next action. An unauthorized deep link shows generic unavailability without leaking entity, source or story details. |

## Interaction Primitives

- Native controls handle navigation and operation. Tabs expose selected state and support keyboard navigation. Links expose citation and evidence targets and retain return focus.
- Wide layouts place source and review content side by side. Selecting an anchor reveals the matching citation, and the source location remains available as text. Allow an accessible text-based view at every width.
- Use explicit named buttons for review actions. [ASSUMPTION] Additional single-character shortcuts are a pilot experiment. Any offered shortcuts can be turned off or remapped and stay inactive in editable controls.
- Use a confirmation step for a scoped approval, material return, export or direct dispatch. Include exact item counts and scope boundaries, and revalidate on submit.
- Request changes, missing inputs or evidence through the workflow’s permitted actions. Exploratory heatmaps, private calibration scores, automatic notifications and optional bulk interactions require validation before backlog commitment.

## Accessibility Floor

- Design to the strategy’s WCAG 2.2 AA target. Verify conformance in implementation.
- Follow semantic heading and landmark order. Provide scoped row and column headers and an accessible focus view for the matrix. Retain labels and actions at 200% zoom, with primary controls in reading order.
- Provide full keyboard access, visible focus, one modal focus boundary and focus restoration. Keep blocker explanations, source references and provenance available on focus or activation.
- Provide a text label alongside every state and icon. Announce important async results, errors and scope changes through appropriate live regions without announcing every processing tick.
- Respect reduced-motion settings. Preserve text equivalents for document highlights and recorded change diffs.

## Responsive & Platform

| Layout | Expected behavior |
|---|---|
| Wide review | Document outline, source and structured obligations can share the workspace. The gap matrix favors comparison. |
| Constrained width | Collapse the outline into a disclosure. Keep source and focus detail available with user-controlled panels, stack approval and evidence blocks, and bring key actions into normal reading order. |
| Phone and high zoom | Use the same responsive web surface with one review pane at a time. Preserve exact scope, citations and visible blocker reasons. Dedicated notification and mobile-specific approval experiences are outside the current design commitment. |

## Key Flows

The strategy names illustrate roles. These scenarios serve as design examples and usability tasks.

### Flow 1 — Priya catches a wrong extraction

1. Priya starts a new assessment from an approved official URL or an authorized English PDF, then opens the pinned artifact and chooses an obligation.
2. The excerpt shows the actor differs from the proposal even though the anchor resolves. Priya corrects the actor, retains the link and leaves the material interpretation ready for Compliance review. A missing annexure also appears in the blocker list with its scope and owner.
3. **Decision point.** The corrected draft is ready for review, while the affected scope still shows the separately owned annexure blocker.

### Flow 2 — Ananya classifies a gap without overstating assurance

1. Ananya opens a selected entity and product scope with profile facts and a pinned baseline. She inspects applicability reasoning and maps the obligation to affected features or processes.
2. A baseline match covers the planned behavior. Ananya records Covered in baseline and leaves implementation Unverified while she requests evidence.
3. **Decision point.** The gap matrix and report preview show both states and the exact baseline excerpt. A closing ticket alone leaves the evidence state unchanged.

### Flow 3 — Rajesh signs an eligible scope

1. Rajesh opens an assigned Compliance review and compares source, facts, dates and exclusion rationale to the immutable scope revision.
2. One scope is blocked because its trigger and cited material are unresolved. Another scope is independently eligible.
3. **Decision point.** Rajesh approves the eligible scope with rationale. The other scope stays blocked. History records the individual signer and exact version. Later material changes refresh eligibility for the affected scope.

### Flow 4 — Vikram hands off a reviewed batch

1. Vikram reviews the proposed story, linked approved gap, field provenance and testable acceptance criteria. He checks that every included scope has current Compliance approval and every unknown date has a documented nonblocking disposition.
2. He approves the exact batch as the separate Product approver. The authorized delivery user validates mapping and exports CSV. The assessment report uses a separate approval path for its included scope.
3. **Decision point.** A material source change can prevent a new export or attempt and flag an existing handoff for review, while preserving the original event. In enabled P1, a timeout remains uncertain until reconciled, and confirmed successes never enter the retry set.

## Release and Validation Decisions

- Preserve P0 CSV and reports. Confirm whether an additional Product approval applies to assessment report export before accepting Story 5.3. Keep report gate separate from Jira mapping validation.
- Test verification speed, missed obligations, correction severity and comprehension with historical materials permitted by the partner. Treat the strategy’s per-claim speed and interaction hypotheses as validation questions. The PRD defines the benchmark and release measures.
- Confirm launch coverage, allowlists, document limits, supported partner mappings, accessibility results and the applicable uncertainty rules during implementation and partner validation.
