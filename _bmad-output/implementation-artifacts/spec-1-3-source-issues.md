---
title: Surface missing or unreadable source material
type: feature
created: '2026-11-30'
status: done
route: dispatch
baseline_commit: 42df8e5ad60183c98ad46039fa01a8de966d0207
review_loop_iteration: 0
context:
  - _bmad-output/implementation-artifacts/epic-1-context.md
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Analysts need to compare a publication with extracted evidence and identify unreadable pages or referenced annexures that were not found in the extracted document. A clean extraction status alone cannot establish that all relevant material is present.

**Approach:** Preserve the original preview and page-linked extracted text, and add deterministic annexure-reference checks. When a reference has no matching extracted heading, show it as unconfirmed and create a blocking review dependency. Only a named Compliance reviewer can resolve that candidate, with a recorded reason; the system must never assert that an annexure is absent solely because extraction did not find it.

## Boundaries & Constraints

**Always:** Keep source bytes immutable; escape extracted content; retain original page numbers; label OCR as requiring verification; keep partial, unreadable, and truncated pages visible; tie candidate references to the exact extracted quote; preserve the existing source-coverage blocker; and make approval wait for unresolved material dependencies. Use deterministic matching only and state what was and was not found.

**Never:** Treat a textual reference as proof the annexure is absent, silently waive a possible blocker, remove original-document access, change the source snapshot during review, or let a model infer document completeness.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| Complete annexure | A source references Annexure A and extracted pages include an Annexure A heading | Show the reference and matching page as located; do not create a missing-material blocker | Ambiguous heading stays unconfirmed |
| Unconfirmed annexure | A source references Annexure A but no matching heading exists in extracted text | Show the exact reference as “not located in extracted text”; add a blocking Annexure dependency to a new assessment | Do not claim absence; Compliance must verify and record disposition |
| Partial scan | A page is unreadable or extraction is partial | Preserve page number and original-page link, label the limitation, and retain a source-coverage blocker | Keep approval blocked until resolved or explicitly scoped out |
| Repeated reference | A source references the same annexure more than once | Create one candidate per normalized annexure identifier and retain a source quote | Ignore exact duplicates without losing the first quote |
| Unsafe source text | Extracted text contains HTML or UI-like content | Render it as escaped text and never interpret it as markup or instructions | Continue safe display; report parser status separately |

</frozen-after-approval>

## Code Map

- `circular_app/inspection.py` owns the side-by-side source view, PDF page navigation, HTML locators, and visible extraction warnings. Preserve its HTML escaping and sandboxed original PDF preview.
- `circular_app/pdf.py` formats page-specific extraction outcomes and OCR labels. Reuse page markers and do not renumber pages; missing or truncated pages remain visible.
- `circular_app/evidence.py` contains deterministic source-reference extraction with exact quotes and locators. Reuse it or factor a narrow annexure helper; do not use the LLM provider to infer completeness.
- `circular_app/workflow.py` creates assessment dependencies and blocks Compliance approval while a material dependency remains unresolved. Extend this path so unconfirmed annexures become reviewable, blocking dependencies and only Compliance can disposition the generated candidate.
- `circular_app/workspace.py` renders dependency evidence and blockers. Reuse its existing dependency action and show enough context for an assigned analyst to find the source reference.
- `tests/test_inspection.py`, `tests/test_pdf.py`, `tests/test_workflow.py`, and `tests/test_review_delivery_e2e.py` cover source rendering, page gaps, blocker behavior, and approval gates. Add exact-citation, duplicate-reference, Compliance-disposition, and unsupported-headings cases.
- `spec-1-1-register-an-official-circular.md` records the previous story’s source intake decisions and tests.

## Tasks & Acceptance

**Execution:**
- [x] `circular_app/evidence.py` — add exact, normalized annexure reference and heading matching that returns source quotes and page locators without asserting absence.
- [x] `circular_app/inspection.py` — show each reference as located or not located in extracted text, and keep the original-page path visible.
- [x] `circular_app/workflow.py` — seed one blocking dependency per unconfirmed annexure on assessment creation and source repin; require Compliance identity and rationale to disposition candidates.
- [x] `circular_app/workspace.py` — display candidate evidence and owner/status in the blocker list; keep existing scope approval gate.
- [x] `tests/test_inspection.py`, `tests/test_workflow.py`, `tests/test_review_delivery_e2e.py` — verify matching, missing, repeated, unreadable, and authorized-disposition cases.

**Acceptance Criteria:**
- Given a source reference to an annexure and a matching extracted heading, when the analyst opens source review, then the reference is shown as located with its page and no missing-material blocker is created.
- Given a source reference without a matching extracted heading, when the analyst opens source review and creates an assessment, then the system says the annexure was not located in extracted text and adds a blocking dependency tied to the source quotation.
- Given an unresolved annexure candidate, when an analyst submits or Compliance approves the affected scope, then approval remains blocked until a Compliance reviewer records a reasoned disposition.
- Given a partial extraction or OCR page, when source review opens, then original page links, original page numbers, and extraction warnings remain visible and the scope stays blocked as required.

## Implementation Notes

## Spec Change Log

## Review Triage Log

| Verdict | Finding | Evidence / route |
|---|---|---|
| medium → patch | `Needs manual inspection` HTML, OCR, and truncated extraction states could avoid the source-coverage blocker. | `source_blockers()` only blocked empty or `Partial extraction` states. Route to a blocker for every status that is not fully verified text; preserve explicit Compliance disposition. |
| medium → defer | Candidate dates and references are advisory and are not independently resolved before approval. | This is a broader Story 2.3 review-policy gap, not introduced by the source-issues behavior; retain as unresolved review work. |
| medium → defer | Gap destination is optional in the mapping form. | This belongs to the broader Story 3.4 mapping contract; source-issues acceptance does not define destination validation. |
| medium → defer | Baseline originals are stored but lack a download/inspection route. | This belongs to Story 3.2 baseline management and is outside the frozen source-material intent. |
| medium → defer | Obligation anchors do not carry a parser-result identifier. | The current source snapshot digest and literal anchor checks provide the source-issues guarantee; parser artifact identity is an architecture/retention follow-up. |
| medium → defer | PDF extraction is synchronous and has no persisted progress UI. | This is an operational processing concern for deployment hardening; the current story preserves page-level failures and retry behavior. |
| medium → defer | Audit retention filters reads but does not purge source and audit records. | The README explicitly identifies database retention and purge as deployment tasks; the review does not alter that scope. |
| medium → defer | CSV exports can contain relative links when no workspace origin is configured. | Direct Jira creation already requires an HTTPS origin; local CSV export remains available for the loopback MVP and partner-origin validation is a release gate. |
| medium → patch | Grouped stories can lose links to secondary gaps during CSV/Jira handoff. | Grouping preserves `linked_gaps`, but export construction used only `gap_id`; preserve every linked gap in emitted traceability links. |
| medium → defer | Pilot metadata fields accept arbitrary de-identified codes without detecting direct identifiers. | The pilot workflow stores operator-supplied metadata only; identifier policy and design-partner governance remain a pilot operations decision. |
| medium → defer | Activity metrics can count approvals later invalidated by a material change. | This is a pilot analytics definition issue outside source inspection; retain for pilot measurement hardening. |
| low → patch | Sprint status says every story is `done` while acceptance evidence labels several stories `Review`. | Align the tracker with the documented local-acceptance versus external-evidence distinction. |
| false | Deferred-work text said custom Jira mapping was still absent. | Local custom-field mapping is now implemented and the deferred record was updated to describe only partner-project validation. |
| medium → patch | HTML boilerplate parsing can remain in ignore mode after a void element. | A void tag such as `<br>` must not increase the ignored-container depth; add a focused parser regression test. |
| medium → patch | The unreliable-HTML state lacks the approval blocker. | Same verified source-coverage defect as the first finding; the separate row is retained per review protocol. |
| medium → patch | Grouped-story secondary gaps are omitted from handoff traceability. | Same verified export defect as the grouped-story finding; the separate row is retained per review protocol. |
| medium → patch | Non-string Jira mapping values can raise `TypeError` instead of a user-facing configuration error. | Validate both custom-field IDs and mapped story-field names before membership checks. |
| high → patch | All-OCR pages can reach approval without a source-coverage blocker. | OCR is explicitly marked for verification; treat OCR-only extraction as unresolved coverage until Compliance disposes it. |
| medium → patch | The authenticated PDF extraction route has no HTTP-level success/failure regression test. | Storage tests do not exercise the CSRF-protected POST route or its retry response; add WSGI coverage. |
| medium → patch | Enabled Jira actions have no application-route regression test. | Client and workflow fixtures pass, but route wiring and persisted outcome handling are untested; add a controlled enabled-Jira WSGI test. |
| medium → resolved | Browser PDF rendering and page-fragment navigation are not verified in a supported browser. | Safari manual check completed against an isolated two-page PDF fixture: protected inline preview rendered, page links were visible, and selecting Page 2 changed the URL to `#page-2`; representative publisher scans remain a release calibration item. |
| medium → patch | Audit retention cutoff has no HTTP-boundary test. | Direct workflow filtering passes, but authenticated audit requests are not covered; add an application-level retention test. |

## Verification

**Commands:**
- `python3 -m unittest tests/test_intake.py tests/test_review_delivery_e2e.py` — passed (23 tests).
- `python3 -m unittest discover -s tests` — passed (77 tests).
- `python3 -m compileall -q circular_app tests` — passed.
- `git diff --check` — passed.

**Manual checks:** Safari authenticated against the loopback app and opened an isolated two-page PDF fixture. The source page rendered the protected inline PDF preview, displayed page 1/page 2 extracted anchors and original-page links, and selecting Page 2 navigated to `#page-2`. Representative RBI/NPCI scanned publications with Tesseract were not available in this local run and remain a release calibration item.
