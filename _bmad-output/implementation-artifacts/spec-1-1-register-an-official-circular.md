---
title: Bootstrap and register an official circular
type: feature
created: '2026-11-29'
status: done
route: dispatch
baseline_commit: 42df8e5ad60183c98ad46039fa01a8de966d0207
review_loop_iteration: 0
---

<frozen-after-approval>

## Intent

Turn the static assessment register into a runnable application and implement Story 1.1. An authorized analyst can register an official circular and inspect its stored provenance.

## Boundaries & Constraints

Apply PRD FR-01, NFR-01 and NFR-03 and Architecture AD-1–AD-3 and AD-6. Use workspace-scoped authorization. Allow configured publisher HTTPS destinations only, validate redirects before following them, and bound retrieval time and size. Preserve source bytes and SHA-256, original and final URLs, issuer, parse state, title, reference and publication date where evidenced. Show unknown metadata explicitly. Reuse the UX register layout and visual tokens. Later backlog stories deliver PDF upload, OCR, AI-assisted obligations, approvals and Jira.

## I/O & Edge-Case Matrix

| Given | When | Then |
|---|---|---|
| Authorized analyst and a supported publisher URL | The analyst imports a publication | Save a workspace-scoped source and display its metadata and parse status |
| Supported publication with absent metadata | The analyst imports it | Preserve the source and surface unavailable fields |
| A redirect to an unapproved destination | An import follows the response | Reject the destination before any retrieval and show why |
| Timeout, invalid response or oversized publication | The analyst imports the source | Surface the failure and retain prior records |
| Repeated content or changed content at a known source | The analyst imports again | Deduplicate identical bytes within the workspace or retain the existing and new versions |
| A user without permission | The user attempts import or inspection | Deny before fetching or exposing source details |

</frozen-after-approval>

## Code Map

- The PRD and UX Strategy in the planning artifacts PRD run define scope and terminology.
- The architecture spine defines source ownership, evidence identity and access boundaries.
- The epic breakdown and sprint tracker define Story 1.1 and its acceptance criteria.
- The sprint change proposal reconciles UX behavior with existing scope and priorities.
- The UX handoff provides the assessment register HTML reference.

## Tasks & Acceptance

- [x] Bootstrap the runtime, workspace authorization and persistence once the application boundary is confirmed.
- [x] Implement the publisher intake adapter and versioned source storage.
- [x] Connect intake and resulting provenance to the assessment register.
- [x] Verify accepted and rejected URLs, metadata omissions, repeat import, changed content and access denial with controlled fixtures.

## Implementation Notes

- Proceeded with the standalone application boundary. Python standard library and SQLite provide a dependency-free local build while framework selection for deployment remains open.
- Implemented authenticated local intake, publisher destination checks, immutable source versions, content deduplication, and provenance inspection. Tests exercise the HTTP contract with a controlled publisher fixture.
- Live publisher imports and production workspace security still need validation. DNS waits are bounded by the retrieval deadline, and HTML imports honor the publisher-declared charset when present. The full Python 3.11 suite passes locally.

## Spec Change Log

## Review Triage Log

| Verdict | Finding | Evidence / route |
|---|---|---|
| false | Diff included Python bytecode cache files. | The files match `.gitignore` and are absent from `git ls-files --others --exclude-standard`; the review diff assembler included ignored files, so they are not part of the workspace change set. |
| medium → patch | DNS lookup could exceed the 15-second import deadline. | `connect_public()` now waits for DNS only until its connection deadline and reports timeout. Added a slow-DNS regression test; the 60-test suite passes. |
| false | Duplicate content loses a subsequent publisher URL alias. | The repeat is explicitly reported as an existing source, and the retained source record continues to show the URL from which its bytes were originally registered. No separate source record is asserted for the duplicate attempt. |
| medium → patch | HTML import ignored the response charset. | `fetch()` now retains the declared HTML charset and `parse_publication()` uses it with a UTF-8 fallback. A Windows-1252 fixture verifies decoded title text. |
| medium → defer | Configured custom Jira required fields cannot be mapped in preview. | The Jira preview builds only the supported default fields; custom field mapping belongs to gated Story 6.1 and remains a follow-up before a partner Jira configuration is enabled. |
| false | Audit history is hidden before Product approval. | PRD and architecture make Compliance the scope approver; Product approval is required for story handoff and may be an additional report gate. Audit access is scoped to Compliance-approved revisions. |
| false | README omits the supported Python runtime and test setup. | README states Python 3.11 or later and provides the unittest command. |
| false | An empty entity grant creates an unusable account. | Empty grants intentionally yield no entity access; authorization remains deny-by-default and an administrator can use this to disable an account without granting workspace access. |
| medium → defer | HTML text status may be triggered by navigation or boilerplate alone. | The parser exposes extracted text and does not claim semantic completeness. Add representative RBI/NPCI HTML quality checks under Story 1.3 before relying on HTML extraction for source review. |
| false | Duplicate content loses original publisher metadata and URL. | Deduplication returns the original record with its preserved provenance and visibly reports that the content is already registered; it does not overwrite the original source identity. |
| false | Audit access after Compliance approval but before Product approval should be denied. | This state is Compliance-approved for audit/history. Product approval guards delivery handoff; the cited reviewer test does not establish an access-control defect. |
| medium → patch | DNS lookup could stall before socket timeout begins. | Same root cause as the bounded-DNS finding above; fixed with deadline-bounded resolver wait and the focused regression test. |
