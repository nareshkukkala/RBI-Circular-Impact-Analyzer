# Epic 1 Context: Register and inspect a circular

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Give analysts a versioned, inspectable publication record with trustworthy provenance and visible extraction issues. This establishes the pinned source evidence needed for later obligation review, while preventing unavailable metadata, unsafe sources, duplicate content, or unreadable pages from silently entering assessment.

## Stories

- Story 1.1: Register an official circular
- Story 1.2: Upload and version a supplied PDF
- Story 1.3: Inspect extracted text and source issues

## Requirements & Constraints

- Accept supported RBI/NPCI publisher URLs and customer-supplied English PDFs, including supported scans. Record issuer, title, circular reference, publication date, provenance, content hash, and parse status; flag unavailable metadata. Keep publisher verification separate from customer-supplied provenance.
- Identify identical content within workspace scope. Changed content for a known publication creates a distinct version and preserves the earlier snapshot.
- Show original document with extracted text and locators to page, clause, section, or table. Surface failed pages, missing annexures, unsupported formats, and unreliable extraction. If missing material could affect a decision, block the affected scope until resolved or explicitly scoped out with evidence.
- Treat retrieved and uploaded content as untrusted. Enforce file type/size and parsing safeguards; restrict retrieval to approved publisher hosts and validate redirects. Reject disallowed redirect destinations.
- Apply workspace/entity authorization and protect stored and transported data. Support configured retention/deletion; keep raw documents and extracted text out of standard telemetry.
- Processing must expose progress and failed stages. Retry recoverable work without duplicate records and preserve completed work. Proposed pilot target: first draft within five minutes at p95 for supported text-based circulars up to 30 pages; show progress and manual-review pages for longer or scanned documents.

## Technical Decisions

- The Sources module owns publication snapshots, parsed artifacts, and anchor resolution. Store original content and provenance separately from parser output.
- Pin source and parse versions. Anchors identify the exact immutable original or parse artifact, typed location, and matching excerpt or excerpt hash. Reprocessing creates a new parse result while retaining prior anchor targets under retention policy.
- Compare content hashes within workspace scope; changed known publications become new versions.
- Use durable, staged processing with persisted progress/outcomes. Retries resume failed stages and retain completed work; record parser version and run configuration. Document text cannot issue tool instructions or authorize actions.
- Application commands and queries carry verified workspace context; queued work rechecks current access.

## UX & Interaction Patterns

- Present the original alongside extracted text. Selecting an anchor reveals its matching location, with source location available as text.
- Make processing state durable and legible: show stage progress, failed pages, and missing material; keep completed results visible and provide retry for the failed stage.
- Keep blocker explanations beside the affected action. Preserve accessible text views, keyboard access, visible focus, and responsive reading order; use status text as well as color/icons.

