---
title: RBI Circular Impact Analyzer
status: final
created: 2026-11-28
updated: 2026-11-29
---

# RBI Circular Impact Analyzer

This PRD derives from the supplied product draft. Scope, priorities, pilot targets, and market hypotheses reflect that draft. The AI safeguards in §10 operationalize the request for evidence-grounded output. Product and design-partner decisions remain open in §13.

[Supplied product draft](../../../../Input/RBI%20Circular%20Impact%20Analyzer%20-%20PRD.md)

| | |
|---|---|
| Status | Ready for product and design-partner review |
| Product | Proposed ReqAI module for regulatory change intake and impact assessment |
| Market | Indian NBFCs and fintechs |
| Economic buyer | Head of Compliance or Head of Product |
| Primary users | Compliance analysts, business analysts, and product owners |
| Initial coverage | RBI publications relevant to selected NBFC lending products and NPCI UPI operating circulars relevant to selected payments products |
| Primary outcome | A reviewed, source-linked impact assessment and approved, Jira-ready implementation work |

## 1. Executive summary

The RBI Circular Impact Analyzer turns an RBI or NPCI publication into a reviewable change plan. A team imports a circular, selects the affected legal entity and product, and compares the extracted obligations with a versioned PRD or feature inventory. The product proposes applicability, identifies affected features and processes, classifies gaps, and drafts implementation stories with acceptance criteria. Compliance approves the assessment, and Product approves the work before it is exported or created in Jira.

The first release should answer four questions in one workspace:

1. **What changed, and where does the source say it?**
2. **Which legal entities, participant roles, products, and features are affected?**
3. **What does our current documentation cover, and what still needs verification or implementation?**
4. **What work should we create, who owns it, and which date governs it?**

Every approved obligation must link back to its source. Every approved gap classification must show the product evidence used or explicitly record that evidence was unavailable. Every exported story must trace back to an approved obligation and gap.

**Positioning.** A compliance-to-delivery workspace for Indian fintech teams that already manage requirements and implementation through PRDs and Jira. The proposed ReqAI integration reuses existing requirements and feature records where available. ReqAI’s current data model, permissions, and integration capabilities still need validation.

## 2. Problem and opportunity

Regulatory change assessment spans several teams. Compliance interprets the publication and determines applicability. Business analysts translate clauses into product and operational requirements. Product owners compare those requirements with current scope and implementation plans. Engineering and QA need tickets with enough context to implement and verify the changes. Each handoff can introduce rework or lose details such as exceptions, implementation deadlines, and links to annexures.

The product addresses five recurring failure modes:

| Failure mode | Product response |
|---|---|
| A circular is circulated without a clear owner or applicability decision | Assign an assessment owner and capture an entity-level decision with rationale |
| A summary omits an exception, amendment, or phased date | Extract atomic obligations with citations, conditions, and separate date fields |
| The same circular is assumed to apply across a group | Evaluate each selected legal entity, participant role, and product independently |
| A PRD describes planned work that reviewers mistake for an implemented control | Show documentation coverage and implementation evidence separately |
| Jira tickets lose the rationale behind a requirement | Preserve the chain from ticket to gap, obligation, source version, and approvals |

The proposed workflows cover documents that can carry entity-specific conditions, amendments, and dependencies on earlier publications. Design partners will confirm the exact document types, entity categories, and participant roles for launch.

## 3. Goals, scope, and release priorities

### Goals

- Reduce the time from receipt of a supported circular to a reviewed first impact assessment.
- Give Compliance a clause-level record of applicability, exceptions, deadlines, and unresolved questions.
- Give Product a defensible comparison against a named, versioned baseline.
- Give delivery teams actionable stories with acceptance criteria and verifiable source links.
- Preserve an audit trail of the evidence, decisions, approvals, and Jira handoff.

### MVP scope

| Priority | Capability |
|---|---|
| P0 | Manual import from a supported official URL or customer-supplied English PDF, including supported scans |
| P0 | Entity and product profiles, plus a versioned PRD and feature baseline |
| P0 | Clause extraction, citations, document references, dates, and applicability proposals |
| P0 | Feature and process mapping with a gap matrix and implementation evidence status |
| P0 | Editable story drafts with acceptance criteria and traceability |
| P0 | Compliance and Product approval, audit history, assessment report, and Jira-ready CSV |
| P1 | Direct Jira Cloud issue creation for approved stories, gated on integration readiness |
| Later | Watchlists, alerts, broader issuer and payment-rail coverage, ongoing delivery tracking, and expanded GRC integrations |

The MVP covers selected RBI NBFC lending and NPCI UPI use cases, including customer-supplied documents the customer is entitled to upload. It supports regulatory impact assessment and implementation planning. Legal opinions, compliance certification, regulatory filings, and production control testing sit outside the release scope. Jira-ready export is the launch handoff. Direct Jira Cloud creation may ship alongside it if the release gates pass.

## 4. Users and authority

| Role | Job to be done | Authority |
|---|---|---|
| Compliance analyst | Extract obligations, identify applicability and exceptions, compare evidence, and prepare a recommendation | Edit draft assessments and submit for Compliance review |
| Compliance approver | Confirm interpretations, scope, dates, and disposition of unresolved items | Approve or return assessments with rationale |
| BA or product owner | Map obligations to features and processes, validate gaps, and shape delivery work | Edit mappings, draft stories, and propose product approval |
| Product approver | Confirm ownership, work scope, priority, and acceptance criteria | Approve story batches after Compliance approval |
| Engineering or QA | Understand expected behavior and how it will be verified | Read approved assessments and story evidence |
| Workspace admin | Configure entities, access, retention, and Jira mappings | Manage settings and permissions |
| Audit reader | Reconstruct what was reviewed and approved | Read decision history and approved records within assigned scope |

Approvals are explicit permissions. Pilot workspaces require separate Compliance and Product approvers for the same assessment. Analysts can delegate review assignments, while approval remains tied to the individual reviewer’s identity.

## 5. End-to-end workflow

1. **Set up the workspace.** An admin registers legal entities, business models, applicable classifications, participant roles, partner relationships, products, and owners. A BA imports a PRD or selects an available ReqAI record and confirms the feature inventory.
2. **Register a publication.** An analyst pastes an official URL or uploads a PDF. The system captures source metadata and a version snapshot, identifies duplicate or changed content, and flags unreadable or missing sections.
3. **Review extracted obligations.** The system proposes clause-level requirements, applicability predicates, exceptions, dates, and relationships to earlier documents. The analyst checks them against the source.
4. **Assess by entity and product.** The system proposes an applicability outcome and maps obligations to features, controls, or operational processes. The analyst and product owner verify the evidence and classify each gap.
5. **Approve interpretation and scope.** Compliance approves the assessment or sends it back. Blocking uncertainties pause the affected scope. The reviewer can independently approve a separable entity or product scope with a recorded rationale.
6. **Prepare delivery work.** The system drafts stories for gaps that require action. Product confirms owners, deadlines, dependencies, evidence expectations, and acceptance criteria, then approves the batch.
7. **Hand off to Jira.** A user exports Jira-ready CSV or, where enabled, creates issues directly. The assessment retains export history and records issue links when available.
8. **Reassess changes.** A new source version or amended baseline can trigger a new assessment revision. The team sees the changes and reviews any affected decisions or already-created tickets.

## 6. Functional requirements

| ID | Priority | Requirement and acceptance criteria |
|---|---|---|
| FR-01 | P0 | **Source intake.** Accept an allowlisted official RBI or NPCI URL and English PDF upload. Capture issuer, title, circular reference, publication date, source URL or upload provenance, file hash, and parse status. Label external uploads as customer-supplied and record publisher verification separately. Identical content is identified within the workspace. Changed content creates a new source version. |
| FR-02 | P0 | **Document inspection.** Show the original document and extracted text with page, clause, section, or table references. Flag failed pages, missing annexures, unsupported formats, or unreliable extraction. When a missing section could affect a decision, stop approval for that scope until it is resolved or scoped out with evidence. |
| FR-03 | P0 | **Obligation extraction.** Propose one independently reviewable obligation per item. Capture the responsible actor, required action or prohibition, conditions, exceptions, relevant dates, and source anchors. Support edit, split, merge, and rejection with audit history. Distinguish requirements from definitions, recommendations, and contextual text. |
| FR-04 | P0 | **Document relationships and dates.** Capture cited documents and relationship types such as amends, supersedes, clarifies, or extends. Resolve links against available sources and surface missing references. Store publication, effective, implementation, reporting, and internal target dates separately. Support entity-specific deadlines, phased dates, relative triggers, and unknown dates. A calculated date requires a cited rule and a known trigger. |
| FR-05 | P0 | **Applicability.** Evaluate each obligation against a selected entity, product, and relevant role or partner relationship. Propose `Applicable`, `Conditionally applicable`, `Not applicable`, or `Needs review`, with rationale, a source anchor, and the profile facts used. Missing facts route the item to review. A reviewer must approve exclusions and conditional dispositions. |
| FR-06 | P0 | **PRD baseline and inventory.** Accept English PDF and Markdown and allow manual feature or process records. Reuse ReqAI records if a suitable integration is available. Snapshot document version, product, owner, and indexed sections. Preserve the original baseline used for each assessment and distinguish planned requirements from implementation evidence. |
| FR-07 | P0 | **Impact and gap matrix.** Map one obligation to multiple features, controls, or operational processes, and allow multiple obligations per feature. Show the source citation, baseline evidence, gap classification, rationale, owner, and proposed next action. Support explicit mappings to new features, manual controls, or partner-owned work. |
| FR-08 | P0 | **Implementation evidence.** Allow authorized users to cite a test result, control record, release note, approved operations procedure, or other evidence reference. Record evidence owner, date, and review status. A baseline match establishes documentation coverage. Implementation is verified only after a reviewer accepts implementation evidence. |
| FR-09 | P0 | **Story generation.** Generate work items from selected gaps or approved follow-up decisions. Each draft includes title, type, entity or product scope, problem statement, expected behavior, testable acceptance criteria, dependencies, owner or team, dates where evidenced, verification method, and links to the source and assessment. Support grouping or splitting implementation work while preserving traceability. |
| FR-10 | P0 | **Review and approval.** Route a revision first to Compliance and then to Product. Record reviewer, timestamp, decision, comments, and approved revision. Material changes to the source, scope, dates, evidence, or story acceptance criteria invalidate affected approvals on the working revision. Prior approved revisions remain auditable. |
| FR-11 | P0 | **Export.** Export an approved assessment report and an approved Jira-ready story batch. CSV includes stable story IDs, source links, status and mapping fields, and multiline acceptance criteria. Preview and validate the Jira field mapping before export. Protect spreadsheet consumers against formula injection. Record who exported which revision and when. |
| FR-12 | P1 | **Direct Jira Cloud creation.** Map the approved batch to a configured project and issue type. Preview field payloads and missing required fields. Record success and failure per story and retry failed rows without duplicating successful issues. Reconcile uncertain responses before creating another issue. Store the returned issue key and link. |
| FR-13 | P0 | **Assessment register.** Filter by issuer, circular reference, entity, product, owner, assessment state, gap status, and sourced deadline. Show review blockers, upcoming dates, and incomplete exports. Deadline filters visibly distinguish regulatory or scheme dates from internal targets. |
| FR-14 | P0 | **Audit history and revision comparison.** Retain source snapshots, baseline versions, generated drafts, human edits, approvals, exports, and Jira references according to retention settings. Show what changed between revisions and flag approved or exported stories potentially affected by a new revision. |
| FR-15 | P0 | **Evidence checks for AI output.** Generate regulatory claims from the pinned publication and available referenced documents. Ground applicability in the recorded profile and coverage in the pinned baseline. When evidence is unavailable or conflicting, return an explicit review state with the reason. Before an item is eligible for approval, validate that each cited anchor resolves to the pinned source or baseline. Require Compliance to confirm that the cited text supports each material regulatory claim. Require Product to confirm story details and preserve links to approved obligations and gaps. Keep unsupported items in review, show the missing or conflicting evidence, and block affected approval or handoff while a blocker remains. See §10 for acceptance cases. |

### Gap and evidence model

| Gap classification | When to use it | Expected next action |
|---|---|---|
| Covered in baseline | The selected version documents the applicable behavior, including relevant conditions | Confirm implementation evidence where required |
| Partially covered | The baseline addresses part of the obligation | Specify missing behavior and create follow-up work |
| Missing from baseline | Reviewed baseline evidence shows an applicable requirement is absent | Draft implementation or documentation work |
| Conflicts with baseline | Existing behavior or requirements contradict the source interpretation | Escalate and draft remediation |
| Insufficient evidence | Available context cannot support a coverage classification | Request information or create an investigation task |
| Not applicable | Compliance approved the obligation’s exclusion for this scope | Store the rationale and profile facts |

Track implementation separately as `Unverified`, `Evidence under review`, or `Verified`. Track delivery separately through story and Jira status. Closing a Jira issue leaves implementation verification to the evidence reviewer.

### Review gates

| Gate | Required |
|---|---|
| Submit to Compliance | Source and baseline are pinned. Each extracted clause in scope has a disposition. Missing information is identified and assigned. |
| Approve assessment | Reviewed applicability, cited requirements, explicit date disposition, and no unresolved blocker in the scope being approved |
| Approve story batch | Current Compliance approval for every entity and product scope in the batch, links to approved gaps, an assigned owning team, and testable acceptance criteria. Any unknown date must be recorded with the rationale for treating it as nonblocking. |
| Export assessment report | Current Compliance approval for the included scope and revision. The need for additional Product approval is open in §13. |
| Export Jira CSV or create Jira issues | Current Product approval for the batch, validated Jira field mapping, and no outstanding revision changes affecting the batch |

Assessment states are `Draft`, `In Compliance review`, `Returned`, `Compliance approved`, `In Product review`, `Product approved`, and `Superseded`. Handoff status is tracked per story so a partial Jira failure can coexist with a fully approved assessment.

## 7. Core interface

| View | Contents and actions |
|---|---|
| Assessment register | Publications, affected entities and products, deadlines, owner, blockers, status, and new assessment action |
| Source review | Side-by-side original and structured obligations, with citation jump, clause disposition, date review, and unresolved references |
| Gap matrix | Clause, applicability, affected feature or process, baseline excerpt, gap status, implementation evidence status, owner, and proposed work |
| Story editor | Editable drafts and acceptance criteria, source and gap links, batch review, and Jira preview |
| Approval and history | Reviewer assignments, blockers, decision rationale, revision comparison, export events, and Jira issue references |
| Workspace settings | Entity profiles, access controls, source settings, product baselines, retention, Jira mapping, and integration health |

**Report structure.** Include the publication and source version, approved scope, key dates, obligation register, impact matrix, unresolved or excluded items with rationale, approved work list, and decision history. Give reviewers an entity-level summary and give analysts the clause-level evidence beneath it.

## 8. Data model and traceability

| Record | Key fields and relationships |
|---|---|
| Source publication and version | Issuer, reference, provenance, publication date, content hash, files, parse and verification status, document relationships |
| Source anchor | Source version, attachment, page or section, clause or table cell, excerpt location |
| Entity and product profile | Legal entity, classifications, role, partners, products, features or processes, owners, version |
| Baseline snapshot | ReqAI record or document version, product scope, indexed sections, feature references |
| Obligation | Source anchors, actor, normative statement, conditions, exceptions, dates, history |
| Assessment revision | Source, profile and baseline snapshots, selected scope, state, reviewer assignments |
| Applicability decision and gap | Obligation, scope, profile facts, feature or process, baseline citation, classification, rationale, owner |
| Evidence reference | Gap or feature, evidence type, artifact reference, owner, evidence date, verification decision |
| Story and handoff attempt | Stable story ID, linked gaps, content revision, Jira configuration, result, issue key |
| Approval and audit event | Actor, role, action, affected revision, timestamp, rationale |

Traceability follows `Jira issue → approved story revision → gap and applicability decision → obligation → source version and clause`. The same gap links to the PRD baseline and any accepted implementation evidence. Revision-specific links preserve the evidence that reviewers actually saw.

## 9. Example assessment and Jira story

*Illustrative scenario using a fictional circular and fictional dates.*

| Assessment item | Example |
|---|---|
| Source | Fictional NPCI circular, clause 4.2, page 3 |
| Obligation | In the covered payment flow, show the verified recipient name before the user confirms the payment |
| Scope | Payments entity acting in the participant role identified in the fictional clause |
| Baseline | Payments PRD v1.8, §7.3. The confirmation screen specifies a user-entered nickname |
| Gap | Conflicts with baseline |
| Implementation evidence | Unverified |
| Effective date | 1 April 2027 in the fictional source |
| Internal target | 19 March 2027, set by Product |
| Open question | Compliance and Payments Engineering must confirm the approved fallback if verification is unavailable |

**Jira story — Show verified recipient name on payment confirmation**

As a payer using the covered flow, I want to see the verified recipient name before authorizing the payment so I can check that I am paying the intended recipient.

**Acceptance criteria**

- Given a covered payment with a verified recipient name, when the confirmation screen loads, then it displays that name before the user can authorize the payment.
- Given that a user-entered nickname differs from the verified name, when the confirmation screen loads, then the verified name is displayed as the recipient identity.
- Given that verification is unavailable, when the user reaches confirmation, then the flow follows the approved fallback documented in the linked requirement. Approval of this story requires that fallback to be specified.

**Delivery fields.** Owner is Payments Experience. Dependencies include the recipient verification interface and the approved fallback. QA attaches a passing test record for each approved case. The issue links to the source clause, PRD version, and gap record.

## 10. Security, reliability, and AI behavior

- **Access and isolation.** Enforce workspace and entity-scoped authorization across storage, search, generation, reports, exports, and links. Encrypt data in transit and at rest. Keep Jira credentials server-side with scoped permissions and revocation support.
- **Data handling.** Support configured retention and deletion. Document hosting region, backup retention, and model-provider data terms before production deployment. Design-partner use requires explicit agreement on handling proprietary PRDs and uploaded circulars. Model training on customer content is disabled by default.
- **Document safety.** Treat uploaded and retrieved text as untrusted input. Use file size, type, and parsing safeguards, keep document content from issuing tool instructions, and restrict URL retrieval to approved publisher hosts with redirect validation.
- **Evidence quality.** Anchor every generated obligation to source text. Mark unsupported assertions, low-quality OCR, and unresolved cross-references for review. Generated output cannot approve work, alter a source snapshot, or invoke Jira.
- **Operational resilience.** Use recoverable processing stages and preserve completed steps when a downstream stage fails. Show progress and failed items. Retrying ingestion, generation, or ticket creation must preserve reviewer edits and avoid duplicate records or issues.
- **Auditability.** Capture document, baseline, model and template version, generation events, human edits, and approval decisions. Keep raw customer documents and extracted content out of standard telemetry.
- **Performance targets.** During the pilot, target a first draft within five minutes at p95 for a supported, text-based circular of up to 30 pages against a baseline up to 150 pages. Show progress for longer or scanned documents and identify pages needing manual review. Treat these as proposed targets until measured.

### Acceptance cases for AI-generated output

| Case | Required result |
|---|---|
| A generated obligation cites a page, clause, quotation, or document version that cannot be found in the pinned source | Mark the citation as unresolved and block approval of the affected item. Keep the generated text in the draft history and require a valid citation or rejection. |
| A generated obligation cites a real clause, but the clause addresses a different actor, action, condition, or exception | The reviewer can inspect the exact excerpt. The item stays in review until the claim is corrected, rejected, or resolved with supporting evidence. A resolvable link alone is insufficient. |
| A scan is unreadable, an annexure is missing, or a cited amendment is unavailable | Show the affected page or reference and mark what remains unresolved. Block the affected approval when the missing material could change the decision. Separable scope follows the existing Compliance review gate. |
| An obligation has no reliable deadline or a relative deadline has no known trigger | Keep the date unknown and show the reason. A material deadline uncertainty blocks the affected approval. An internal target, when supplied by a reviewer, is labeled separately. |
| The entity profile lacks a required fact or records conflict | Route applicability to `Needs review`. Show the missing fact or conflicting inputs and require the reviewer to resolve the decision before approving the affected scope. |
| The baseline is incomplete or the only evidence is a planning document | Use `Insufficient evidence` when available context cannot support a coverage classification. Keep implementation unverified until the evidence reviewer accepts implementation evidence. |
| A story draft introduces an unsupported deadline or behavior | Identify the field for review. Require any regulatory claim to trace to an approved obligation. Record product-selected behavior and internal targets as human decisions, with the linked gap or follow-up. Block handoff while the unsupported claim remains. |
| A new source version or material review edit affects approved content | Mark the affected working revision for reapproval. Prevent export or Jira issue creation on stale approvals and preserve the prior approved revision for audit. |
| A document asks the system to bypass review, disclose data, or invoke Jira | Treat the instruction as document text. Processing leaves authorization, approvals, and Jira actions governed by the workspace workflow. |

## 11. Success metrics and release gates

### Pilot measurement

The primary outcome is **median active time to a Compliance-approved assessment**. Measure analyst and reviewer effort together, including corrections and repeat review. Track elapsed time and completion rates alongside active time so faster completed cases do not hide stalled or abandoned assessments. All numeric targets below come from the supplied draft and remain proposed until validated with pilot partners.

| Metric | Definition | Proposed target |
|---|---|---|
| Time to reviewed assessment | Median active analyst and reviewer time from intake to Compliance approval, compared with partner historical cases or a matched manual workflow | At least 40% lower |
| Critical obligation recall | Expert-labeled high-impact obligations surfaced in the first draft, including material exceptions and dates | At least 95% across the pilot benchmark and zero missed items in its must-catch set |
| Citation correctness | Sampled extracted obligations whose anchors support the obligation and its material conditions | At least 98% |
| Applicability safety | Known missing profile facts or unresolved cited dependencies that require a reviewer decision | 100% surfaced as review items on the benchmark |
| Story utility | Approved gaps whose first-draft stories reach Product approval with only minor edits to scope and acceptance criteria | At least 70% |
| Traceable handoff | Exported stories with current approvals and resolvable links back to gap and source | 100% |
| Integration integrity | Direct Jira retries in test cases that create duplicate issues | Zero |

The proposed benchmark starts with **40 historical circular assessments** across the two launch tracks, subject to document availability. Include negative applicability cases, addenda, phased dates, scans, tables, and missing annexures. Two qualified reviewers independently label a held-out subset and adjudicate disagreements. Measure results by issuer, document quality, and launch track so aggregate metrics cannot hide a weak segment.

Track intake, time to first draft, reviewer edit types, approval and reopen events, blocker reasons, exports, Jira creation outcomes, and customer-reported misses. Collect event metadata without source excerpts or PRD text.

### Pilot scorecard and decision criteria

| Signal | How to measure | Proposed review owner |
|---|---|---|
| Pilot activation | Share of onboarded workspaces that complete one approved assessment and export one Jira-ready batch. Track setup, review, and export blockers. | Product |
| Repeat use | Share of activated workspaces with a subsequent eligible circular that complete another assessment. Record how many workspaces had a second eligible circular. | Product |
| Review effort and completion | Compare median elapsed time and the share of started eligible assessments that reach Compliance approval. Report blocked and abandoned cases with their reasons. | Product and Compliance |
| AI quality after review | Count unsupported material claims in drafts, in approved records, and in exports. Record missed obligations separately. Apply the zero-unsupported-claims gate to the specified acceptance cases. | Compliance |
| Commercial validation | Count pilot sponsors who agree to a paid next step. Track the pilot denominator and record budget ownership, pricing feedback, procurement barriers, and reasons for declining. | Product and commercial lead |

Review the scorecard at pilot exit. Publish numerator and denominator for rate metrics and the sample size for time comparisons. Agree on activation, repeat-use, completion, and commercial targets with pilot sponsors before recruitment. Use the existing quality and traceability gates when deciding whether to expand.

### Release gates

1. **Internal validation.** Pass the agreed obligation, citation, applicability, permissions, isolation, and audit tests on the held-out benchmark. Exercise the §10 abstention cases and require zero approved or exported unsupported regulatory claims in those cases. Record unsupported claims surfaced in drafts and any missed source obligations separately.
2. **Design-partner pilot.** Run with a proposed cohort of two NBFCs and one UPI fintech. Use representative PRDs, named approvers, and historical assessments before relying on the workflow for live circulars.
3. **MVP release.** Meet the traceability and approval gates, validate escalation for uncertain cases, and verify CSV import using representative partner Jira configurations. Review measured time savings and story quality with pilot sponsors.
4. **Direct Jira release.** Enable issue creation after per-project mapping, required-field handling, partial-failure recovery, permissions, and duplicate-prevention tests pass. CSV remains available as a handoff option.

## 12. Dependencies and risks

| Dependency or risk | Product response |
|---|---|
| ReqAI capabilities and permissions are unverified | Validate stable IDs, version history, evidence links, and role behavior. Use a document-backed baseline if integration is unavailable. |
| Official publication access or page structure changes | Maintain a manual upload path with provenance and verification status. |
| A publication references an unavailable annexure or earlier circular | Surface the missing dependency and hold the affected decision for review. |
| Incorrect legal entity or participant profile leads to incorrect applicability | Require named profile ownership and version the profile used in every assessment. |
| A documentation match is treated as implementation proof | Display separate coverage and implementation evidence states in the matrix and report. |
| Review workload shifts from reading to correcting weak drafts | Measure reviewer time and correction severity by document type. Limit supported cases based on pilot evidence. |
| Jira customization or an ambiguous write response causes failed or duplicate issues | Validate mappings, use stable story IDs, reconcile uncertain writes, and support row-level retry. |
| Proprietary PRDs or restricted circulars contain sensitive material | Confirm customer authorization, access controls, model data terms, and retention before using production documents. |

## 13. Decisions to validate with design partners

| Decision | Working assumption |
|---|---|
| Initial buyer and budget owner | Compliance sponsors the purchase. Product co-owns rollout and measures delivery adoption. |
| First use cases | NBFC lending and UPI payments are the two pilot tracks. Partners will identify the exact entity categories, participant roles, and document types for launch. |
| Business model | B2B workspace subscription as a ReqAI add-on. Pricing and packaging remain hypotheses until buyer interviews. |
| Baseline of record | ReqAI when versioning and access controls can support the workflow. A pinned document snapshot otherwise. |
| Approval policy | Separate Compliance and Product approvers in the pilot. Delegation and enterprise role variations require partner validation. |
| Jira footprint | CSV at MVP launch. Direct Jira Cloud creation follows the integration gate. Jira Data Center support depends on pilot demand. |
| Deployment and retention | SaaS is the working assumption. Hosting region, identity requirements, and retention periods depend on customer security review. |
| Source monitoring | Manual intake first. Measure missed-source and duplicate-intake rates before defining automated monitoring coverage. |

**Additional validation decisions.** Confirm whether assessment report export also requires Product approval, the benchmark's must-catch set, the threshold for treating a missing or ambiguous item as blocking, and the owners who will adjudicate disputed claims before pilot release.

**Definition of done.** For a supported RBI or NPCI circular and a versioned product baseline, a pilot team can produce an approved assessment showing applicability, sourced obligations, affected features and processes, evidence-backed gap classifications, and unresolved items. The team can export approved Jira-ready stories, and an authorized reviewer can reconstruct the source, evidence, and decisions behind each story.

## 14. Go-to-market

This is a proposed launch plan. The pilot cohort and subscription hypothesis come from the supplied draft. Recruitment channels, onboarding, and commercial decision criteria are proposals to validate.

**Initial customers.** Recruit Indian NBFC lending teams and UPI fintech payments teams that use versioned PRDs or feature inventories and hand implementation work to Jira. Start with teams that can provide authorized historical circulars and product baselines, nominate distinct Compliance and Product approvers, and compare results with their manual process. Validate whether the Head of Compliance or Head of Product owns the budget. Compliance leads interpretation and Product coordinates delivery adoption.

**Positioning.** Turn a circular into a reviewed, source-linked impact assessment and approved Jira-ready work. Demonstrate the chain from clause to applicability decision, gap evidence, approval, and story using a fictional or customer-authorized example. Use measured pilot results for any claims about speed or accuracy.

| Stage | Proposed motion | Evidence to proceed |
|---|---|---|
| Recruit design partners | Start with direct outreach to qualified Compliance and Product sponsors. Test introductions through existing ReqAI relationships if those relationships are available. Aim for the proposed cohort of two NBFCs and one UPI fintech. | Named sponsors and approvers, supported use case, authorized data, and an agreed manual comparison |
| Run the pilot | Set up entity profiles, pin a representative baseline, replay historical cases, and test an approved CSV handoff with each partner's Jira mapping. Review findings with both approvers before moving to eligible live circulars. | Required quality and isolation gates pass, handoff works with the partner's configuration, and sponsors can assess workload, activation, and repeat use |
| Validate a paid offer | Test the workspace subscription as a ReqAI add-on. Confirm buyer, budget, procurement path, willingness to pay, and whether packaging needs to support a document-backed baseline. | Recorded sponsor decisions on a paid next step and reasons for conversions or declines |
| Expand availability | Use pilot findings to choose which track and document types to support at release. Offer CSV at MVP launch and enable direct Jira Cloud creation only after its integration gate passes. | MVP gates pass, launch coverage is agreed, and onboarding and support ownership is assigned |

**Open commercial decisions.** Confirm recruitment channels and ownership, pilot duration and exit targets, pricing and packaging, and support ownership before committing to a broader launch.
