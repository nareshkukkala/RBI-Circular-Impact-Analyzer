# RBI Circular Impact Analyzer — UX Strategy

Nov 29, 2026 · @naresh

Aligned to the [approved PRD](prd.md). The [UX design handoff](../../ux-designs/ux-RBI%20Circular%20Impact%20Analyzer-2026-11-29/DESIGN.md) and [experience specification](../../ux-designs/ux-RBI%20Circular%20Impact%20Analyzer-2026-11-29/EXPERIENCE.md) describe the proposed design.

## Executive summary

The UX has to make a compliance reviewer comfortable signing their name under an AI-assisted assessment. Speed counts only if that trust holds. Every design decision below follows from one thesis: **evidence comes first, AI second, and decisions belong to named people**.

The PRD proposes at least a 40% reduction in median active time to a Compliance-approved assessment. The pilot will test whether three UX behaviors contribute to that outcome.

1. **Faster verification of straightforward claims.** The proposed 10-second target will be tested in research. Each AI proposal sits next to its source excerpt, so a reviewer confirms or rejects it without hunting through a PDF.
2. **Blockers that show up early and explain themselves.** Missing annexures, unknown triggers, and missing profile facts surface as soon as they are detected, not at the approval gate.
3. **Handoffs without rework.** Compliance, BA, Product, and Engineering each see the same chain of evidence, framed for the decision they own.

The main design risk is the one the PRD calls out: review work could shift from *reading* to *correcting weak drafts*. The strategy treats correction cost as a first-class UX metric and designs the review surface around it.

**What this document commits to:** seven experience principles, a role-based information architecture, screen strategies for the six core views, a trust-and-uncertainty pattern library for AI output, a unified status language, a research plan tied to the pilot cohort (2 NBFCs and 1 UPI fintech), and a phased UX roadmap aligned with the PRD release gates.

## Experience principles

Seven principles guide every design trade-off. When two of them conflict, the one higher in the list wins.

| # | Principle | What it means in the product | Anti-pattern we refuse |
| --- | --- | --- | --- |
| 1 | **Source before summary** | Every claim renders with its anchor and excerpt one click or hover away, and side by side on wide screens | AI summaries shown without a visible path back to the clause |
| 2 | **Proposals, never verdicts** | AI output is styled and worded as a draft ("Proposed: Applicable") until a named human confirms it | AI states that look identical to approved states |
| 3 | **Uncertainty is a state, not a failure** | `Needs review`, `Insufficient evidence`, and `Unknown date` are first-class, styled calmly, with a clear next action | Red error styling for normal ambiguity, which trains users to ignore red |
| 4 | **Documented ≠ implemented** | Coverage and implementation evidence appear as two separate visual channels everywhere | One combined "green tick" for coverage |
| 5 | **One chain, many lenses** | Every role sees the same traceability chain (clause → obligation → gap → story → Jira), framed for their decision | Separate per-team copies that drift apart |
| 6 | **Blockers explain themselves** | Each blocker names what is missing, why it matters, who owns it, and what unblocks it | A disabled "Approve" button with no explanation |
| 7 | **Dense but calm** | A professional, information-dense layout with restrained color, built for 4-hour review sessions | Consumer-style cards and whitespace that hide the data |

Principle 2 deserves emphasis. The PRD says generated output cannot approve work. The UI has to make that rule *visible*: AI content keeps a distinct proposal treatment until a reviewer acts on it, and approval always shows the reviewer's name, never "System".

## Users, mental models, and jobs

Four illustrative personas represent the working roles. Engineering and QA, workspace admins, and audit readers are supporting roles. They hold very different mental models of the same artifact: Compliance thinks in *clauses and liability*, BAs in *requirements and coverage*, Product in *scope and dates*, and Engineering in *tickets and tests*. The UX bridges those models instead of forcing one onto everyone.

| Persona | Mental model | Top pain today | What they must trust | UX implication |
| --- | --- | --- | --- | --- |
| **Priya, Compliance analyst** (primary, heaviest user) | A circular is a set of clauses, each with an actor, condition, and exception | Re-reading 30-page PDFs and annexures. Exceptions and phased dates get lost in email summaries | That nothing material was missed or misattributed | Split-pane source review, keyboard-first triage, and a "what's left" counter |
| **Rajesh, Compliance approver** | "I am accountable if this is wrong" | Can't see quickly how an analyst reached a conclusion | The reasoning chain and that blockers are really resolved | An entity-level summary that drills into clause evidence. Approval shows exactly what is being signed |
| **Ananya, BA / product owner** | Obligations map to features, processes, and controls | Matching clauses to PRD sections by hand. Planned work gets mistaken for live behavior | That the baseline match is real and current | Baseline excerpts shown inline. A coverage vs. implementation split |
| **Vikram, Product approver** | Work items, owners, deadlines, dependencies | Tickets arrive without rationale or with invented deadlines | That every regulatory date or behavior in a story is sourced | Field-level provenance badges in the story editor. Regulatory and internal dates styled differently |
| Engineering / QA | "What do I build and how do I prove it?" | Ambiguous tickets with no acceptance criteria | Acceptance criteria and the linked clause | Authorized read-only access to approved stories and evidence through the shared workspace |
| Workspace admin | Entities, roles, integrations | Profile errors cause applicability errors downstream | That the profile is correct and versioned | Guided profile setup with missing-fact indicators |
| Audit reader | "Reconstruct what was known and decided, and when" | Evidence scattered across email and Jira | Immutability and revision fidelity | Time-travel view of any approved revision |

**Design priority order:** Compliance analyst > Compliance approver > BA > Product approver > others. The analyst spends the most hours in the tool, and their throughput drives the primary metric. The approver's confidence decides whether the product gets adopted at all.

## End-to-end journey

The two most emotionally loaded moments are **stage 3 ("did the AI miss something?")** and **stage 5 ("am I comfortable signing?")**. Design investment is weighted toward them.

| Stage | Lead role | User's question | Emotional risk | Design response |
| --- | --- | --- | --- | --- |
| 1. Set up workspace | Admin, BA | "Is our entity profile complete enough to trust?" | Tedium, so fields get skipped | List missing required facts and any affected decisions the system can identify |
| 2. Register publication | Analyst | "Did it parse everything? Is this a duplicate?" | Silent parse failure | Parse health card: pages read, unreliable OCR, annexures found or missing, duplicate/version match |
| 3. Review obligations | Analyst | "Is this right, and what did it miss?" | Anxiety, then automation complacency | Side-by-side triage. A manual sweep of unreviewed or unlinked text. Prototype candidate highlights as a research aid |
| 4. Assess by entity/product | Analyst, BA | "Does it apply to *us*, and are we covered?" | Confusing documented with built | Applicability shows the profile facts used. Separate coverage and implementation columns |
| 5. Approve interpretation | Compliance approver | "Am I comfortable signing this?" | Fear of accountability, so approval gets delayed | Approval summary: scope, dates, exclusions with rationale, blockers resolved, what changed since last review |
| 6. Prepare delivery work | BA, Product approver | "Are these stories real work with real dates?" | Invented deadlines leaking into Jira | Field provenance badges. Regulatory dates locked to the source. Internal targets labeled as human decisions |
| 7. Hand off to Jira | Product | "Will this break our Jira or create duplicates?" | Integration distrust | CSV mapping preview and row validation at MVP. Direct Jira row outcomes and safe retry after the P1 gate |
| 8. Reassess changes | Analyst, approvers | "What does the amendment change for work in flight?" | Change blindness | Revision diff with an impact fan-out: affected obligations → gaps → stories → Jira issues |

**Moments that matter.** Three micro-moments get bespoke design and usability testing: the first time an analyst catches an AI error (it should feel like a win, not a betrayal), the first approval signature, and the first amendment that hits already-exported work.

## Information architecture and navigation

The IA is **object-centric, not role-centric**. Everyone works inside the same assessment revision, and role only changes the default tab, the emphasis, and what is editable. That keeps a single source of truth and supports the PRD's "one chain" traceability.

| Workspace area | Contents |
| --- | --- |
| Assessments | My assignments and the full assessment register |
| Assessment detail | Source review, Gap matrix, Story editor, and Approval and history |
| Workspace settings | Profiles, baselines, permissions, retention, source settings, and Jira mapping |

The four assessment tabs follow workflow order and remain navigable within permissions. People can work in parallel while approval and handoff actions enforce their prerequisites.

- **Role-based landing:** analysts open on Source review, BAs on Gap matrix, Product on Story editor, approvers on Approvals.
- **Persistent scope switcher** (entity × product) in the assessment header. Every view filters to it, matching the PRD's per-scope evaluation.
- **Revision pin** always visible ("Rev 7 · Source v2 · Baseline v1.8"), so nobody confuses the working copy with an approved revision.
- **Search.** The MVP register filters by circular reference and the other FR-13 fields. Test cross-object search separately if register navigation leaves gaps.

## Key screen strategies

Each of the six PRD views gets one job, one primary action, and one success test. Two of them, **Source review** and **Gap matrix**, are where users spend most of their hours, so they get the deepest design and the earliest prototypes.

### Assessment register: "What needs my attention today?"

- Default view is a **personal work queue** (my assignments, my blockers, approvals waiting on me), with the full register one tab away.
- Deadline column separates regulatory dates (solid) from internal targets (outlined), as FR-13 requires.
- Each row shows an assessment progress strip (Intake → Obligations → Assessment → Compliance → Stories → Product → Handoff) so a stalled stage is visible. On mixed assessments, show which scope is active or blocked.
- Primary action: **New assessment**. Proposed usability task: find overdue or blocked items and identify the affected scope. Measure accuracy and time.

### Source review: "Is each obligation faithful to the text?"

- **Three-pane layout:** document outline (left), original PDF with highlighted anchors (center), obligation cards (right). Hovering a card highlights its clause. Selecting text in the PDF offers "Create obligation from selection".
- **Review coverage experiment.** Test a heatmap that cues unreviewed text. It cannot establish that every obligation was identified. Use the expert-labeled benchmark to measure recall.
- **Keyboard triage.** Edit, split, merge, reject and move between obligations using labeled controls. Test optional shortcuts scoped to the review panel, disabled inside editable controls. Analyst disposition does not approve regulatory meaning.
- Each card shows actor, action, conditions, exceptions, and dates as structured fields, not prose, so a missing exception reads as an empty field.
- Unresolved references (amendments, annexures) pin to the top as a dependency tray.

### Gap matrix: "Where are we exposed?"

- Rows are obligations, grouped by entity × product scope. Columns: applicability, mapped feature/process, baseline excerpt, **coverage**, **implementation evidence**, owner, next action.
- Coverage and implementation are separate columns with distinct icon families (see Status language), so documentation coverage can never pass for verification.
- Two modes: **matrix** (scan and filter) and **focus** (one obligation, its full evidence, mapping candidates ranked with reasons). Many-to-many mappings show as chips with counts.
- Batch controls may help with navigation or assignment. Material claims and scoped approvals retain individual evidence checks.

### Story editor: "Is this ticket buildable and honest?"

- Each field carries a **provenance badge**: *From obligation* (locked to source), *Product decision* (human-entered), or *AI proposal* (needs confirmation). Unsupported regulatory claims get an inline flag that blocks handoff (FR-15).
- Support editable, testable acceptance criteria. Given/When/Then rows and automated lint are prototype ideas.
- Preview CSV fields and validation results using the partner mapping. Issue payload preview is part of gated P1 direct Jira.

### Approval and history: "What exactly am I signing?"

- An approval sheet summarizes scope, key dates, exclusions with rationale, resolved blockers, and a **diff since the last approved revision**.
- Approval requires confirmation that the evidence supports each material claim in scope. Test whether prompting approvers to open each material excerpt improves accuracy. Opening an item alone does not confirm it.
- The signature block shows the reviewer's name, role, timestamp, and revision ID. The audit timeline is filterable by actor and event type.

### Workspace settings: "Is our foundation correct?"

- Guided setup for versioned entity profiles, with missing facts and affected decisions where known.
- Integration health panel for Jira mappings and source allowlists, plus a test-export dry run.

## Designing trust in AI output

The goal is **calibrated trust**: reviewers should rely on the AI exactly as much as the evidence warrants. The two failure modes are distrust (re-reading everything, which wipes out the 40% saving) and complacency (approving unsupported claims, which breaks the zero-unsupported-claims gate). The patterns below map one to one onto the PRD §10 acceptance cases.

| PRD §10 case | UX pattern | What the user sees | Blocks |
| --- | --- | --- | --- |
| Citation cannot be found in the pinned source | **Broken anchor** | Struck-through anchor chip, "Citation not found in v2 of source", actions: *Re-anchor* or *Reject* | Approval of that item |
| Real clause, wrong actor/condition/exception | **Excerpt diff** | Excerpt shown with the AI's extracted actor/condition highlighted against the text. A reviewer check: "Does the excerpt say this?" | Item stays in review until confirmed |
| Unreadable scan / missing annexure / unavailable amendment | **Dependency tray** | Pinned panel listing each gap with page thumbnail, why it matters, owner, and *Upload* / *Scope out with evidence* | Affected scope only, with separable scopes still approvable |
| No reliable deadline / unknown trigger | **Unknown date chip** | A neutral "Date unknown: trigger not defined" chip, never a blank. Internal target shown in a separate lane | Approval when marked material |
| Profile lacks a fact or conflicts | **Missing fact prompt** | "Needs review: entity role for UPI participant not recorded" with a one-click jump to the profile field | Affected scope |
| Baseline incomplete or planning-only | **Evidence pair** | Use `Insufficient evidence` when coverage cannot be established. A planning document may establish coverage. Implementation requires separately accepted evidence | Show the evidence issue and its scope. Block approval if the issue could change the decision |
| Story adds an unsupported deadline or behavior | **Provenance flag** | Field outlined, "Not traceable to an approved obligation", options: *Link supporting obligation*, *Correct claim*, or *Record a genuine Product decision* | Handoff |
| New source version affects approved content | **Stale approval banner** | "3 approved items changed in v3" with a fan-out diff to impacted stories and Jira issues | Export and Jira creation |
| Document text tries to instruct the system | **Quarantined text** | Shown as plain document content, never as UI or a system message. Optional "instruction-like text detected" note for the analyst | Nothing. Workflow governs |

### Rules for showing confidence

- **No raw percentages.** "87% confident" invites false precision and is hard to calibrate. Use three evidence-based tiers instead: *Direct quote match*, *Inferred from context*, *Weak or conflicting evidence*. Each tier describes the evidence, not the model's internal confidence.
- Rationale is always **specific and checkable**: "Applies because the profile records role = PSP bank (profile v4)", not "This obligation likely applies".
- AI text uses a consistent proposal style (subtle tinted background plus a *Proposed* label) that disappears only when a named reviewer confirms it.

### Countering automation complacency

- **Research only.** Test whether optional prompts improve review. A spot check never substitutes for Compliance confirmation of material claims.
- Test whether aggregate correction patterns are useful to reviewers. Any personal feedback requires separate pilot agreement.
- **Must-catch seeding** in the benchmark (PRD §11) doubles as a UX test: does the interface lead reviewers to catch the seeded issues?

## Status language

The interface distinguishes assessment state, applicability, coverage, implementation evidence, story handoff, and date type. Mixing them in one color system is the single most likely way this UI misleads an auditor. Each channel gets its own **shape family**, and color carries meaning only within a channel.

Assessment states follow PRD §6. Show scope-specific approval and return alongside the working revision. Keep per-story delivery state separate.

Approval states use the accent only when a named person has signed. AI-proposed content never uses the accent.

| Channel | Values (from PRD) | Shape family | Color logic |
| --- | --- | --- | --- |
| Assessment state | Draft, In Compliance review, Returned, Compliance approved, In Product review, Product approved, Superseded | Pill with stage icon | Neutral → accent on signed approval. Returned = warning |
| Applicability | Applicable, Conditionally applicable, Not applicable, Needs review | Square tag | Needs review = amber outline. Not applicable = muted with rationale on hover |
| Gap (coverage) | Covered in baseline, Partially covered, Missing from baseline, Conflicts with baseline, Insufficient evidence, Not applicable | Document icon with fill level | Conflicts = critical. Insufficient evidence = hatched neutral, never red |
| Implementation evidence | Unverified, Evidence under review, Verified | Shield icon | Only *Verified* uses the success color |
| Story handoff | Not exported, Exported (CSV). P1: Created in Jira, Failed, Outcome uncertain | Arrow icon | Show retry only for eligible definite failures. Uncertain outcomes require reconciliation before retry |
| Date type | Regulatory/scheme, internal target, relative, unknown | Date chip | Solid = sourced. Outlined = internal. Dashed = unknown or relative without trigger |

**The success color is reserved** for two moments: a signed approval and *Verified* implementation. If green appears anywhere else, users learn to read green as "fine", and the product starts overstating assurance.

## Content design and microcopy

In a regulatory product, words are part of the control surface. A loose label can turn into a compliance misstatement. Content design gets a dedicated owner and a glossary that Compliance signs off before the pilot.

**Voice:** precise, neutral, never reassuring beyond the evidence. The product never says "compliant", "safe", or "done". It says what was reviewed, by whom, against which version.

| Situation | Don't write | Write |
| --- | --- | --- |
| AI applicability proposal | "This applies to you" | "Proposed: Applicable to NBFC-ML Lending (profile v4, clause 3.1)" |
| Coverage match | "Compliant" | "Covered in baseline: Payments PRD v1.8 §7.3. Implementation unverified" |
| Blocked approval | "Cannot approve" | "2 items block approval: Annexure B is missing (affects 4 obligations). Upload it or scope it out with evidence" |
| Unknown date | (blank) | "Date unknown: the source sets a relative deadline with no defined trigger" |
| Stale approval | "Out of date" | "Source v3 changed clause 4.2 after approval. Reapproval needed for 3 items" |
| Jira partial failure | "Export failed" | "12 of 14 stories created. 2 failed on missing field 'Component'. Retry won't duplicate the 12" |
| Exclusion | "Not relevant" | "Not applicable, approved by R. Mehta: entity does not act as issuer (profile v4)" |

**Glossary rules.** Use the PRD's exact state names (`Needs review`, `Insufficient evidence`, `Verified`) everywhere: UI, report, CSV, and Jira. Clearly separate regulatory, scheme, and internal dates in every label. Always prefix the issuer (RBI / NPCI) to circular references.

**Language.** Use English for the proposed MVP interface and supported document scope. Localized interfaces and text-expansion targets remain design options.

## Accessibility, density, performance, and recovery

**Proposed design target: WCAG 2.2 AA.** Validate the implemented experience with keyboard, screen reader, zoom, focus, and contrast checks before claiming conformance.

- Status is never conveyed by color alone. Every state has an icon shape and a text label, which also helps with colorblind-safe palettes.
- Full keyboard operation of the triage, matrix, and story flows, with a visible focus ring and a `?` shortcut sheet.
- PDF highlights are announced to screen readers with their clause reference. The structured obligation fields are the accessible equivalent of the visual highlight.
- Text resizes to 200% without loss of function in the matrix (columns collapse into a focus view).

**Density.** Design primarily for 1440–1920 px desktop, with three density settings (comfortable, default, compact). At narrow widths, stack the evidence and review panes with navigation to the corresponding excerpt. Test device support with pilot partners. Approval notifications and device-specific workflow restrictions remain outside the committed design.

**Perceived performance.** The PRD targets a first draft within 5 minutes at p95. Make the wait productive:

- Show completed stages and partial failures. Page-by-page review is an experiment. Pending material still requires disposition before approval.
- Show staged progress and permit users to return to saved assessments. Show estimates only when available. Notifications remain a separate proposal.
- Show failed pages inline as they occur, not in a summary at the end.

**Error and recovery.** Follow the PRD's resilience rules in the UI: completed stages stay visible when a later stage fails, retries preserve reviewer edits (say so explicitly in the retry dialog), and P1 direct Jira exposes eligible failed rows and keeps uncertain outcomes on hold until reconciled. Show saved, unsaved, and conflict states explicitly. Recoverable draft autosave is a proposed interaction, subject to revision and access checks.

## Design system strategy

Start with portable domain patterns for the document-backed flow. Assess ReqAI design-system compatibility when access and integration are confirmed.

**Domain components to build (beyond standard inputs and tables):**

| Component | Purpose | Notes |
| --- | --- | --- |
| Source anchor chip | Links any claim to page/clause/table cell | States: resolved, unresolved, stale (different version) |
| Excerpt card | Shows source text with extracted fields highlighted | Reused in source review, gap matrix, approval sheet, report |
| Obligation card | Structured actor/action/conditions/exceptions/dates | Supports split, merge, and reject with history |
| Status pair | Coverage + implementation shown together but distinct | The core guard against "documented = implemented" |
| Date chip | Typed date (regulatory, scheme, internal, unknown, relative) | Visual style encodes type, and the tooltip shows the rule and trigger |
| Provenance badge | From obligation / Product decision / AI proposal | Used on every story field |
| Blocker callout | What's missing, why, owner, unblock action | One pattern for every gate |
| Revision diff | Side-by-side or inline diff for source, obligations, stories | Includes an impact fan-out view |
| Traceability breadcrumb | Jira → story → gap → obligation → clause | Clickable in both directions from any record |
| Handoff row status | Per-story Jira state with retry | Separates delivery status from assessment state |

**Governance.** One design-system owner. Document component behavior, accessibility, and copy. Choose the component documentation tool during implementation. Color tokens for the status system are locked and changed only through design review, since changing a status color is effectively a change to the control vocabulary.

## UX research and validation plan

Research runs in four waves tied to the PRD release gates. It uses the proposed pilot cohort (2 NBFCs, 1 UPI fintech) and the 40-case historical benchmark. Each wave answers a question that would change the design if the answer were different.

| Wave | Timing (relative) | Method | Participants | Question it answers |
| --- | --- | --- | --- | --- |
| 0. Discovery | Before design freeze | Contextual inquiry: shadow 2–3 real circular assessments per partner. Artifact audit of past emails, spreadsheets, and Jira tickets | 4–6 analysts, 3 approvers, 3 BAs | Where does time actually go today? Which handoffs lose information? |
| 1. Concept tests | Prototype stage | Clickable prototypes of the source-review and gap-matrix layouts (A/B: 3-pane vs. 2-pane + drawer) | 8–10 across roles | Which layout gives the fastest *correct* verification? |
| 2. Benchmark usability | Internal validation gate | Timed tasks on historical circulars with seeded must-catch errors. Think-aloud | 6–8 analysts and approvers | Do users catch seeded errors? What is time per obligation and correction severity? |
| 3. Pilot diary + telemetry | Design-partner pilot | In-product micro-surveys at approval, weekly 30-min check-ins, event telemetry (no content captured) | All pilot users | Is trust calibrated over time? Where do people abandon or stall? |

**Key hypotheses to test**

- [ ] H1: Side-by-side excerpt verification cuts median verification time per obligation by at least 50% compared with PDF-only review.
- [ ] H2: The coverage heatmap raises analysts' detection of unextracted obligations compared with no heatmap.
- [ ] H3: Separate coverage and implementation columns eliminate cases where pilot users report a feature as "done" with no evidence.
- [ ] H4: Mandatory open-before-approve on material items increases approval time by less than 15% while reducing missed blockers.
- [ ] H5: Field provenance badges reduce unsupported regulatory claims reaching Product approval to zero on the benchmark.

**Ethics and data.** Use only customer-authorized documents in research sessions, and keep recordings within partner agreements. Telemetry follows the PRD rule: event metadata only, no source excerpts or PRD text.

## UX metrics

UX metrics are leading indicators for the PRD's outcome metrics. If they move, the outcome metrics should follow. All targets are proposed and get validated in research wave 2.

| UX metric | Definition | Proposed target | Drives PRD metric |
| --- | --- | --- | --- |
| Verification time per obligation | Median seconds from card focus to accept/edit/reject | ≤ 10 s for direct-quote items | Time to reviewed assessment (≥ 40% lower) |
| Correction severity mix | Share of edits that are cosmetic vs. material (actor, condition, exception, date) | Material edits trending down across pilot | Time to reviewed assessment; story utility |
| Seeded error catch rate | Must-catch seeded errors caught by reviewers in benchmark sessions | 100% of must-catch set | Critical obligation recall; citation correctness |
| Blocker time-to-resolution | Median hours from blocker raised to resolved or scoped out | Baseline in pilot, then reduce | Review effort and completion |
| Approval confidence (survey) | "I understood exactly what I was approving" (1–5) at each approval | ≥ 4.3 median | Pilot activation; repeat use |
| Trust calibration gap | Difference between reviewer acceptance rate and measured AI accuracy for that tier | Within ±10 points | AI quality after review |
| Story edit distance | Share of stories approved with minor edits only | ≥ 70% (PRD target) | Story utility |
| Perceived usability (SUS) | System Usability Scale after pilot month 1 | ≥ 72 | Repeat use; commercial validation |

Report rates with numerator and denominator, segmented by issuer, document quality, and launch track, following the PRD's measurement rules.

## UX roadmap, team, and governance

UX work follows the PRD release gates. Review IA and status language with pilot partners before finalizing core views. Research timing and staffing are proposals.

Sequence the work from evidence-review prototypes to benchmark usability, design-partner pilot, and MVP CSV verification. Validate direct Jira separately after its integration gate.

Phase 2 is the accent because the source-review and gap-matrix loop decides whether the 40% time saving is reachable.

**Proposed staffing for the pilot**

| Role | Allocation | Owns |
| --- | --- | --- |
| UX lead / principal designer | 1.0 | Strategy, IA, source review, gap matrix, approvals |
| Product designer | 1.0 | Story editor, register, settings, Jira handoff |
| UX researcher | 0.5–1.0 | Discovery, benchmark usability, pilot diary studies |
| Content designer | 0.5 | Glossary, microcopy, report language (with Compliance) |
| Design-system engineer | 0.5 | Portable domain components and any confirmed ReqAI integration |

**Governance**

- Weekly design critique with Compliance and Product representatives from at least one pilot partner.
- A **UX × AI quality review** every sprint: designers, ML engineers, and a Compliance SME review real reviewer corrections and decide whether each fix belongs in the prompt, the model, or the interface.
- Any change to status vocabulary, state names, or approval friction goes through Compliance sign-off, since these are control-relevant.

## UX risks and open design questions

| UX risk | Why it matters | Mitigation |
| --- | --- | --- |
| Approval fatigue: approvers click through | Unsupported claims slip into exports | Require confirmation of material claims and compare with the last approved revision. Test review prompts in the pilot |
| Correction burden exceeds reading burden | The 40% saving disappears | Measure correction severity by document type. Narrow supported cases, as the PRD allows |
| Status overload: too many chips | Users stop reading states | Use named state labels and progressive disclosure in matrix mode |
| Planned PRD text read as shipped behavior | False assurance to auditors | Status pair component. Coverage alone never shows a green check |
| Profile errors propagate silently | Wrong applicability at scale | Profile version on every decision. Changing the profile triggers a reassessment prompt |
| ReqAI integration UX unknown | Inconsistent or duplicated baseline flows | Design a document-backed baseline as the default path. Treat ReqAI reuse as an enhancement |

**Open design questions to settle with design partners**

- [ ] How should the summary bring each material claim and its evidence into view for a separable scope?
- [ ] Do optional evidence prompts improve accuracy without increasing review burden?
- [ ] Does assessment report export need its own Product approval step? (PRD §13 open.) The handoff describes both policy states.
- [ ] Where should disputed-claim adjudication live: inline comments on the obligation, or a separate dispute queue?
- [ ] Do Engineering and QA need a dedicated view beyond role-scoped read access to approved work and evidence?
- [ ] Which partner Jira configurations define the CSV mapping templates we pre-build?
