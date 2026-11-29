---
status: final
stepsCompleted:
  - step-01-validate-prerequisites
  - step-02-design-epics
  - step-03-create-stories
  - step-04-final-validation
inputDocuments:
  - "prds/prd-RBI Circular Impact Analyzer-2026-11-28/prd.md"
---

# RBI Circular Impact Analyzer - Epic Breakdown

## Overview

This draft maps the confirmed PRD requirements to approved epics and proposed stories. Architecture and UX design contracts are pending.

## Requirements Inventory

### Functional Requirements

- FR-01 (P0) — **Source intake.** Accept an allowlisted official RBI or NPCI URL and English PDF upload. Capture issuer, title, circular reference, publication date, source URL or upload provenance, file hash, and parse status. Label external uploads as customer-supplied and record publisher verification separately. Identical content is identified within the workspace. Changed content creates a new source version.
- FR-02 (P0) — **Document inspection.** Show the original document and extracted text with page, clause, section, or table references. Flag failed pages, missing annexures, unsupported formats, or unreliable extraction. When a missing section could affect a decision, stop approval for that scope until it is resolved or scoped out with evidence.
- FR-03 (P0) — **Obligation extraction.** Propose one independently reviewable obligation per item. Capture the responsible actor, required action or prohibition, conditions, exceptions, relevant dates, and source anchors. Support edit, split, merge, and rejection with audit history. Distinguish requirements from definitions, recommendations, and contextual text.
- FR-04 (P0) — **Document relationships and dates.** Capture cited documents and relationship types such as amends, supersedes, clarifies, or extends. Resolve links against available sources and surface missing references. Store publication, effective, implementation, reporting, and internal target dates separately. Support entity-specific deadlines, phased dates, relative triggers, and unknown dates. A calculated date requires a cited rule and a known trigger.
- FR-05 (P0) — **Applicability.** Evaluate each obligation against a selected entity, product, and relevant role or partner relationship. Propose `Applicable`, `Conditionally applicable`, `Not applicable`, or `Needs review`, with rationale, a source anchor, and the profile facts used. Missing facts route the item to review. A reviewer must approve exclusions and conditional dispositions.
- FR-06 (P0) — **PRD baseline and inventory.** Accept English PDF and Markdown and allow manual feature or process records. Reuse ReqAI records if a suitable integration is available. Snapshot document version, product, owner, and indexed sections. Preserve the original baseline used for each assessment and distinguish planned requirements from implementation evidence.
- FR-07 (P0) — **Impact and gap matrix.** Map one obligation to multiple features, controls, or operational processes, and allow multiple obligations per feature. Show the source citation, baseline evidence, gap classification, rationale, owner, and proposed next action. Support explicit mappings to new features, manual controls, or partner-owned work.
- FR-08 (P0) — **Implementation evidence.** Allow authorized users to cite a test result, control record, release note, approved operations procedure, or other evidence reference. Record evidence owner, date, and review status. A baseline match establishes documentation coverage. Implementation is verified only after a reviewer accepts implementation evidence.
- FR-09 (P0) — **Story generation.** Generate work items from selected gaps or approved follow-up decisions. Each draft includes title, type, entity or product scope, problem statement, expected behavior, testable acceptance criteria, dependencies, owner or team, dates where evidenced, verification method, and links to the source and assessment. Support grouping or splitting implementation work while preserving traceability.
- FR-10 (P0) — **Review and approval.** Route a revision first to Compliance and then to Product. Record reviewer, timestamp, decision, comments, and approved revision. Material changes to the source, scope, dates, evidence, or story acceptance criteria invalidate affected approvals on the working revision. Prior approved revisions remain auditable.
- FR-11 (P0) — **Export.** Export an approved assessment report and an approved Jira-ready story batch. CSV includes stable story IDs, source links, status and mapping fields, and multiline acceptance criteria. Preview and validate the Jira field mapping before export. Protect spreadsheet consumers against formula injection. Record who exported which revision and when.
- FR-12 (P1) — **Direct Jira Cloud creation.** Map the approved batch to a configured project and issue type. Preview field payloads and missing required fields. Record success and failure per story and retry failed rows without duplicating successful issues. Reconcile uncertain responses before creating another issue. Store the returned issue key and link.
- FR-13 (P0) — **Assessment register.** Filter by issuer, circular reference, entity, product, owner, assessment state, gap status, and sourced deadline. Show review blockers, upcoming dates, and incomplete exports. Deadline filters visibly distinguish regulatory or scheme dates from internal targets.
- FR-14 (P0) — **Audit history and revision comparison.** Retain source snapshots, baseline versions, generated drafts, human edits, approvals, exports, and Jira references according to retention settings. Show what changed between revisions and flag approved or exported stories potentially affected by a new revision.
- FR-15 (P0) — **Evidence checks for AI output.** Generate regulatory claims from the pinned publication and available referenced documents. Ground applicability in the recorded profile and coverage in the pinned baseline. When evidence is unavailable or conflicting, return an explicit review state with the reason. Before an item is eligible for approval, validate that each cited anchor resolves to the pinned source or baseline. Require Compliance to confirm that the cited text supports each material regulatory claim. Require Product to confirm story details and preserve links to approved obligations and gaps. Keep unsupported items in review, show the missing or conflicting evidence, and block affected approval or handoff while a blocker remains. See §10 for acceptance cases.

### NonFunctional Requirements

- NFR-01 — **Access and isolation.** Enforce workspace and entity-scoped authorization across storage, search, generation, reports, exports, and links. Encrypt data in transit and at rest. Keep Jira credentials server-side with scoped permissions and revocation support.
- NFR-02 — **Data handling.** Support configured retention and deletion. Document hosting region, backup retention, and model-provider data terms before production deployment. Design-partner use requires explicit agreement on handling proprietary PRDs and uploaded circulars. Model training on customer content is disabled by default.
- NFR-03 — **Document safety.** Treat uploaded and retrieved text as untrusted input. Use file size, type, and parsing safeguards, keep document content from issuing tool instructions, and restrict URL retrieval to approved publisher hosts with redirect validation.
- NFR-04 — **Evidence quality.** Anchor every generated obligation to source text. Mark unsupported assertions, low-quality OCR, and unresolved cross-references for review. Generated output cannot approve work, alter a source snapshot, or invoke Jira.
- NFR-05 — **Operational resilience.** Use recoverable processing stages and preserve completed steps when a downstream stage fails. Show progress and failed items. Retrying ingestion, generation, or ticket creation must preserve reviewer edits and avoid duplicate records or issues.
- NFR-06 — **Auditability.** Capture document, baseline, model and template version, generation events, human edits, and approval decisions. Keep raw customer documents and extracted content out of standard telemetry.
- NFR-07 — **Performance targets.** During the pilot, target a first draft within five minutes at p95 for a supported, text-based circular of up to 30 pages against a baseline up to 150 pages. Show progress for longer or scanned documents and identify pages needing manual review. Treat these as proposed targets until measured.

### Additional Requirements

Architecture input pending. The PRD provides product behavior and data relationships. Technology and deployment choices require separate confirmation.

- PRD §§3–5 — Preserve selected RBI NBFC lending and NPCI UPI scope, explicit roles, distinct Compliance and Product approvers in pilot workspaces, review delegation with individual approval identity, and P0 CSV versus gated P1 direct Jira.
- PRD §6 — Preserve the six gap classifications and their dispositions. Track implementation evidence and delivery status independently. Enforce review gates for the included scopes and revisions. Keep per-story handoff status distinct from assessment state.
- PRD §§7–8 — Cover the six workspace views, entity and clause level report details, and revision-pinned traceability from Jira issue or CSV story to evidence, decision, and source. Preserve historical revisions and compare material changes.
- PRD §10 — Include negative acceptance cases for invalid citations, real citations that fail to support a claim, unavailable documents, unknown dates, missing or conflicting profile facts, inadequate baseline evidence, unsupported story claims, stale approvals, and untrusted document instructions.
- PRD §11 — Track pilot measurement metadata without source excerpts or PRD text. Preserve proposed targets and benchmark conditions, the zero unsupported approved or exported claims gate for specified cases, pilot adoption measures, and release gates for CSV and direct Jira.
- PRD §§12–14 — Keep document-backed baselines available while ReqAI integration is validated. Keep assessment-report Product approval, launch coverage, benchmark and blocking criteria, and commercial milestones open. GTM activities inform pilot readiness.

### UX Design Requirements

UX design contract pending. PRD §7 describes the assessment register, source review with citation jump, gap matrix, story editor, approval and history view, and workspace settings.

### FR Coverage Map

- FR-01 → Epic 1
- FR-02 → Epic 1
- FR-03 → Epic 2
- FR-04 → Epic 2
- FR-05 → Epic 3
- FR-06 → Epic 3
- FR-07 → Epic 3
- FR-08 → Epic 3
- FR-09 → Epic 5
- FR-10 → Epic 4, 5
- FR-11 → Epic 5
- FR-12 → Epic 6
- FR-13 → Epic 4
- FR-14 → Epic 4, 5, 6
- FR-15 → Epic 2, 3, 4, 5, 6

## Epic List

### Epic 1 — Register and inspect a circular

Compliance analysts can register a versioned publication, confirm provenance, and inspect source text or see unreadable and missing material.

**Priority** P0. **FRs** FR-01, FR-02.

Independent entry point. Apply document safety, permissions, and recoverable processing during intake.

### Epic 2 — Review cited obligations, amendments, and deadlines

Compliance analysts can disposition atomic obligations against the pinned source and trace dependencies, deadlines, and exceptions. Unsupported claims remain in review.

**Priority** P0. **FRs** FR-03, FR-04, FR-15.

Builds on Epic 1. Confirm citation resolution and semantic support through the source review view.

### Epic 3 — Assess applicability and product gaps

Analysts and product owners can evaluate each selected entity and product against a pinned baseline, classify gaps, and track evidence of implementation separately.

**Priority** P0. **FRs** FR-05, FR-06, FR-07, FR-08, FR-15.

Builds on Epics 1–2. Use document-backed baselines and ground proposals in recorded profile facts and evidence.

### Epic 4 — Approve and audit scoped assessments

Compliance can find and prioritize assessments, approve eligible scopes, return blocked ones, and reconstruct decisions as evidence changes.

**Priority** P0. **FRs** FR-10, FR-13, FR-14, FR-15.

Builds on Epics 1–3. Deliver Compliance review, register, and revision history. Product approval is added to the delivery workflow in Epic 5.

### Epic 5 — Approve and export Jira-ready work and assessment reports

Product can shape and approve implementation work. Authorized users can export approved assessments and validated Jira-ready CSV, with an auditable link to each decision.

**Priority** P0. **FRs** FR-09, FR-10, FR-11, FR-14, FR-15.

Builds on Epic 4. Keep the report’s additional Product approval requirement open. Apply current approval and scoped handoff gates.

### Epic 6 — Create approved Jira Cloud issues safely

Authorized users can create issues from approved stories, track each outcome, and recover from partial or uncertain writes without creating duplicates.

**Priority** P1. **FRs** FR-12, FR-14, FR-15.

Builds on Epic 5. Enable only after the direct Jira integration gate passes.

## Epic 1: Register and inspect a circular

Give analysts a versioned, inspectable publication record.

### Story 1.1: Register an official circular

As a Compliance analyst,
I want to register a circular from a supported publisher URL,
So that I can review a publication with verifiable provenance.

**Requirements** FR-01, NFR-01, NFR-03.

**Acceptance Criteria:**

**Given** An authorized analyst and an allowlisted RBI or NPCI URL,  
**When** The analyst imports the circular,  
**Then** The system records issuer, title, reference, publication date, URL, content hash and parse status, flagging unavailable metadata.

**Given** A URL or redirect to an unapproved host,  
**When** The analyst attempts import,  
**Then** The system rejects retrieval at that destination and shows the import failure.

### Story 1.2: Upload and version a supplied PDF

As a Compliance analyst,
I want to upload an authorized English PDF,
So that I can assess publications that are unavailable by URL.

**Requirements** FR-01, NFR-02, NFR-03, NFR-05.

**Acceptance Criteria:**

**Given** A supported English PDF within upload limits,  
**When** The analyst uploads it,  
**Then** The system records customer-supplied provenance and publisher verification separately and shows processing status.

**Given** Identical content already registered in the workspace or changed content for that publication,  
**When** The analyst imports the file,  
**Then** The system identifies identical content once and creates a new version for changed content while retaining the earlier snapshot.

**Given** An unsupported file or recoverable parsing failure,  
**When** The analyst uploads or retries the file,  
**Then** The system reports the failed stage, preserves completed work and avoids duplicate records.

### Story 1.3: Inspect extracted text and source issues

As a Compliance analyst,
I want to inspect the original alongside extracted text,
So that I can identify missing or unreadable material before review.

**Requirements** FR-02, NFR-05, NFR-07.

**Acceptance Criteria:**

**Given** A parsed publication,  
**When** The analyst opens source review and selects an anchor,  
**Then** The original and extracted text appear together and the anchor opens the matching page, clause, section or table.

**Given** A scan with unreliable extraction or a missing annexure,  
**When** The analyst views processing results,  
**Then** Failed pages and missing material are identified and potential decision blockers remain visible for scoped review.


## Epic 2: Review cited obligations, amendments, and deadlines

Give analysts reviewable obligations and explicit uncertainty.

### Story 2.1: Draft atomic obligations with citations

As a Compliance analyst,
I want to extract independently reviewable obligations,
So that I can check what the publication requires.

**Requirements** FR-03, FR-15, NFR-03, NFR-04, NFR-06, NFR-07.

**Acceptance Criteria:**

**Given** A pinned publication with obligations and contextual material,  
**When** The analyst requests a draft,  
**Then** Each proposed obligation captures actor, action or prohibition, conditions, exceptions, dates and anchors as supported by the source, and contextual text is distinguished from requirements.

**Given** A generated anchor or quotation absent from the pinned source,  
**When** The proposal is validated,  
**Then** The item remains in review with the unresolved citation and the generated text is retained in history.

**Given** Document text instructing the system to alter approvals or invoke Jira,  
**When** The document is processed,  
**Then** Authorization, source snapshots, approvals and Jira actions are unaffected.

### Story 2.2: Edit and disposition extracted clauses

As a Compliance analyst,
I want to correct, split, merge or reject proposals,
So that the reviewer can distinguish vetted text from generated drafts.

**Requirements** FR-03, FR-15, NFR-04, NFR-05, NFR-06.

**Acceptance Criteria:**

**Given** An obligation with a real citation that covers a different actor, action, condition or exception,  
**When** The analyst checks the excerpt,  
**Then** The item can be corrected, rejected or left unresolved for Compliance and remains ineligible for approval while unsupported.

**Given** A human-edited draft and a failed generation stage,  
**When** The analyst retries generation,  
**Then** Completed stages and human edits are retained and generation records identify source, baseline when applicable, model and template versions.

### Story 2.3: Resolve document relationships and dates

As a Compliance analyst,
I want to record referenced publications and governing dates,
So that I can identify which deadlines and exceptions require review.

**Requirements** FR-04, FR-15.

**Acceptance Criteria:**

**Given** A publication that amends, supersedes, clarifies or extends an earlier source,  
**When** The analyst reviews references,  
**Then** The system records relationship types, links available versions and marks unavailable dependencies for review.

**Given** Fixed, phased, entity-specific and relative dates,  
**When** The analyst reviews dates,  
**Then** Publication, effective, implementation, reporting and internal dates remain distinct and calculated dates require a cited rule and a known trigger.

**Given** A missing trigger or ambiguous material deadline,  
**When** The analyst records its disposition,  
**Then** The date stays unknown with a reason and material uncertainty is available as a blocker for the affected scope.


## Epic 3: Assess applicability and product gaps

Compare obligations with the right entity facts, baseline and implementation evidence.

### Story 3.1: Maintain scoped entity and product profiles

As a Workspace admin,
I want to maintain versioned entity and product details,
So that analysts can assess the relevant legal entity and participant role.

**Requirements** FR-05, NFR-01.

**Acceptance Criteria:**

**Given** An authorized admin,  
**When** The admin records a profile,  
**Then** Business model, entity classification, roles, partner relationships, products and owners are recorded with a version.

**Given** An assessment that uses a profile version,  
**When** The profile changes,  
**Then** The assessment still shows the facts and version used for that revision.

### Story 3.2: Pin a product baseline and feature inventory

As a Business analyst,
I want to pin a product baseline,
So that reviewers can reproduce the comparison.

**Requirements** FR-06, NFR-01.

**Acceptance Criteria:**

**Given** An English PDF or Markdown PRD or manually entered features and processes,  
**When** The business analyst sets the baseline,  
**Then** The snapshot preserves product, owner, document version, available indexed sections and feature references.

**Given** A revised baseline or unverified ReqAI integration,  
**When** The analyst opens an existing assessment or sets a new baseline,  
**Then** The existing assessment retains its pinned snapshot and the document-backed workflow remains available.

### Story 3.3: Propose applicability by scope

As a Compliance analyst,
I want to evaluate an obligation for each selected scope,
So that Compliance can review applicability and exclusions with evidence.

**Requirements** FR-05, FR-15.

**Acceptance Criteria:**

**Given** An obligation and multiple entity, product or role combinations,  
**When** The analyst requests applicability,  
**Then** Each scope has its own Applicable, Conditionally applicable, Not applicable or Needs review result with rationale, source and profile facts.

**Given** Missing or conflicting facts,  
**When** The proposal is shown,  
**Then** The affected scope is marked Needs review with the issue, and conditional or excluded dispositions are surfaced for explicit Compliance approval.

### Story 3.4: Map obligations and classify gaps

As a Product owner,
I want to connect obligations to affected features and processes,
So that delivery teams can see what needs work or investigation.

**Requirements** FR-07, FR-15.

**Acceptance Criteria:**

**Given** An applicable obligation and pinned baseline,  
**When** The product owner adds a mapping,  
**Then** The gap matrix supports many-to-many links and records source citation, baseline evidence or its absence, classification, rationale, owner and next action.

**Given** Existing, new, manual and partner-owned work,  
**When** The product owner classifies the gap,  
**Then** Each mapping can identify its destination and apply the PRD gap definitions, including Insufficient evidence for incomplete evidence and Not applicable only after Compliance exclusion.

### Story 3.5: Review implementation evidence separately

As a Authorized evidence reviewer,
I want to disposition cited evidence,
So that documentation coverage and implementation verification remain independently auditable.

**Requirements** FR-08.

**Acceptance Criteria:**

**Given** A gap with a baseline match or a closed delivery ticket alone,  
**When** The reviewer inspects implementation state,  
**Then** The implementation status remains Unverified without accepted implementation evidence, including when a linked delivery ticket is later closed.

**Given** An authorized evidence reference,  
**When** The reviewer reviews it,  
**Then** The system records the artifact reference, owner, date and decision. It shows Evidence under review while a decision is pending and Verified only on acceptance.


## Epic 4: Approve and audit scoped assessments

Give Compliance explicit approval authority and an auditable assessment history.

### Story 4.1: Submit and assign scoped Compliance review

As a Compliance analyst,
I want to submit a prepared assessment to a named reviewer,
So that decision ownership is clear.

**Requirements** FR-10, FR-15, NFR-01.

**Acceptance Criteria:**

**Given** A draft with pinned source and baseline, dispositions for clauses in scope and assigned missing-information items,  
**When** The analyst submits it,  
**Then** The revision enters Compliance review and shows reviewer assignments and blockers.

**Given** An unpinned baseline, missing disposition or delegated assignment,  
**When** The analyst attempts submission or delegates the assignment,  
**Then** Missing prerequisites block submission and delegation preserves the identity of the individual who ultimately acts.

### Story 4.2: Approve or return a Compliance scope

As a Compliance approver,
I want to disposition each review scope,
So that only supported interpretations can advance.

**Requirements** FR-05, FR-10, FR-15, NFR-04.

**Acceptance Criteria:**

**Given** A scope with sourced claims confirmed by Compliance, reviewed applicability and explicit date disposition,  
**When** An authorized Compliance approver decides,  
**Then** Approval records scope, revision, reviewer, timestamp and rationale; a return shows the reason.

**Given** A mixed assessment with a material ambiguity or unresolved cited evidence affecting only one separable scope,  
**When** Compliance reviews the assessment,  
**Then** The blocked scope cannot be approved and a separable eligible scope can be approved with recorded rationale.

### Story 4.3: Find assessments and deadlines

As a Compliance analyst,
I want to filter and prioritize assessment work,
So that I can see deadlines and review blockers.

**Requirements** FR-13.

**Acceptance Criteria:**

**Given** Assessments with varying issuer, reference, entity, product, owner, state, gap status and dates,  
**When** The analyst filters the register,  
**Then** Matching records display owners, blockers and upcoming dates with regulatory or scheme dates distinguished from internal targets.

### Story 4.4: Compare revisions and preserve approval history

As a Audit reader,
I want to inspect changes and historical decisions,
So that I can reconstruct what reviewers saw.

**Requirements** FR-10, FR-14, FR-15, NFR-06.

**Acceptance Criteria:**

**Given** Approved scopes followed by a material source, scope, date or evidence change,  
**When** An authorized user compares the working and prior revisions,  
**Then** Changes and affected approvals are identified, affected approvals require renewal, and prior decisions remain auditable with pinned snapshots.

**Given** An audit reader assigned to one scope,  
**When** The reader opens a revision or evidence link,  
**Then** Only authorized snapshots, generated drafts, edits, decisions and available handoff records are visible under retention rules.


## Epic 5: Approve and export Jira-ready work and assessment reports

Deliver reviewable implementation work and a verifiable export record.

### Story 5.1: Draft and edit traceable implementation stories

As a Product owner,
I want to draft stories from gaps or approved follow-ups,
So that Engineering and QA can implement and verify expected behavior.

**Requirements** FR-09, FR-15.

**Acceptance Criteria:**

**Given** Selected gaps or approved follow-up decisions,  
**When** The owner generates, edits, groups or splits stories,  
**Then** Drafts carry title, type, scope, problem, behavior, criteria, dependencies, owner, evidenced dates, verification method and valid source and gap links.

**Given** A draft that adds an unsupported regulatory deadline or behavior,  
**When** The owner reviews the draft,  
**Then** The field is flagged for correction and product-selected behavior or internal dates are recorded as human decisions tied to the work.

### Story 5.2: Approve a delivery batch

As a Product approver,
I want to confirm scope, ownership and criteria for a batch,
So that only reviewed work can be handed off.

**Requirements** FR-09, FR-10, FR-15, NFR-01.

**Acceptance Criteria:**

**Given** An approved Compliance scope for every story, valid gap links, owning team and testable criteria,  
**When** A distinct authorized Product approver approves in a pilot workspace,  
**Then** The batch moves through Product review to Product approved and the revision, reviewer, timestamp and decision are recorded.

**Given** A missing team, unsupported claim, blocking unknown date or Compliance approval missing for one included scope,  
**When** The approver attempts approval,  
**Then** The batch cannot be approved and the specific gap is shown; an unknown date qualifies only with nonblocking rationale.

**Given** Material story or assessment changes after approval,  
**When** The working revision is saved,  
**Then** Affected approvals are invalidated and earlier approved versions remain auditable.

### Story 5.3: Export an approved scoped assessment report

As a Authorized assessment user,
I want to export a source-linked assessment report,
So that reviewers can reconstruct decisions outside the workspace.

**Requirements** FR-11, FR-14, FR-15.

**Acceptance Criteria:**

**Given** Current Compliance approval for all included scope and revision and any additional gate confirmed under PRD §13,  
**When** The user exports the assessment report,  
**Then** The report includes source version, entity summary, key dates, obligations, impact and evidence, unresolved or excluded items with rationale, approved work and decisions.

**Given** An unauthorized, stale or unapproved scope,  
**When** The user requests report export,  
**Then** The affected scope cannot be exported and any successful export records the actor, scope, revision and time.

### Story 5.4: Preview and export Jira-ready CSV

As a Authorized delivery user,
I want to validate field mapping before exporting approved stories,
So that a Jira import preserves the work and its evidence.

**Requirements** FR-11, FR-13, FR-14, FR-15.

**Acceptance Criteria:**

**Given** A currently Product-approved batch and configured Jira fields,  
**When** The user previews and exports the CSV,  
**Then** The preview flags mismatches and valid output preserves stable story IDs, status, mapping fields, source links and multiline criteria, with formula-like values exported safely.

**Given** Stale approval, unsupported claims or invalid field mapping,  
**When** The user attempts CSV export,  
**Then** The affected batch is blocked with a reason.

**Given** A successful CSV export,  
**When** An authorized user inspects history or register,  
**Then** The actor, revision, time and incomplete handoffs are visible, and story links resolve to the approved gap and source. When a later revision changes source, scope, dates, evidence or story criteria, history flags affected exported stories and retains their original links.

### Story 5.5: Measure pilot outcomes without document content

As a Product or Compliance lead,
I want to collect pilot evidence and release results,
So that I can evaluate adoption, workload, accuracy and traceability.

**Requirements** FR-14, NFR-06, NFR-07, PRD §11.

**Acceptance Criteria:**

**Given** Historical or matched pilot cases and the agreed benchmark,  
**When** The team evaluates performance and quality,  
**Then** The scorecard reports active and elapsed times, completion and blockers, draft and approved quality, story utility and traceability with denominators and relevant segments.

**Given** A workspace with eligible intake, review and export activity,  
**When** The team evaluates activation and repeat use,  
**Then** The events support the scorecard without source excerpts or PRD content and the proposed performance target is evaluated for the stated document sizes.


## Epic 6: Create approved Jira Cloud issues safely

Provide a gated, recoverable direct Jira handoff.

### Story 6.1: Configure and preview a Jira Cloud handoff

As a Workspace admin,
I want to configure secure project and issue type mappings,
So that approved work reaches the intended destination.

**Requirements** FR-12, NFR-01.

**Acceptance Criteria:**

**Given** An authorized admin and a configured Jira project,  
**When** The admin previews an approved batch,  
**Then** The preview shows mapped issue payloads and missing required fields, and credentials remain server-side, scoped and revocable.

**Given** The direct integration gate has not passed or approvals are stale,  
**When** The user attempts creation,  
**Then** Direct creation is unavailable and the permitted CSV path remains available subject to its own gates.

### Story 6.2: Create and reconcile Jira issues per story

As a Authorized delivery user,
I want to retry partial or uncertain direct handoffs safely,
So that successful issues are tracked without duplicate creation.

**Requirements** FR-12, FR-13, FR-14, FR-15, NFR-05.

**Acceptance Criteria:**

**Given** A currently approved batch, valid mapping and enabled integration,  
**When** The user creates issues,  
**Then** Each story records its outcome and successful rows store the Jira issue key and link.

**Given** A batch with success, failure and an uncertain response,  
**When** The user retries,  
**Then** Successful issues are skipped, uncertain responses are reconciled before another write and only eligible failed stories with current approvals and valid mappings are retried.

**Given** A new assessment revision affecting a previously handed-off story,  
**When** The user views the revision history,  
**Then** The earlier Jira reference is retained and the story is flagged for review.

## Cross-cutting acceptance checks

- Apply workspace and entity authorization to storage, search, generation, reports, exports and evidence links. Verify denial for out-of-scope access. Verify encryption in transit and at rest (NFR-01).
- Verify configured retention and deletion, model training disabled by default, and standard telemetry free of raw documents and extracted text. Record hosting region, backup retention and provider data terms before production. Confirm the partner data agreement before using partner material (NFR-02, NFR-06).
- Confirm signed-off launch coverage, blocker criteria, benchmark must-catch set, and assessment-report approval policy with design partners. Use the PRD §11 benchmark and §10 cases to check unsupported claims, including zero unsupported claims approved or exported in those cases. Before MVP release, verify a successful CSV import in representative partner Jira configurations. Track readiness and commercial validation under PRD §§11 and 14.
