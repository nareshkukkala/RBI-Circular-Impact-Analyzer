---
title: 'Keep parser and model processing evidence-safe'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '378241c0db53c10cf55577ac1303e2fc8db5e5f7'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-4-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-4-2-retry-failed-stages-without-losing-reviewed-work.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Parser and local-model safeguards exist, but document instructions are not covered by an end-to-end safety contract and persisted proposals do not consistently retain validation state, parser/configuration provenance, typed anchors, or explicit evidence blockers. Unsafe or oversized outcomes can otherwise become generic retries without a durable reason for review.

**Approach:** Treat source text and parser/model output as untrusted evidence at every boundary. Add a proposal validation/provenance contract, stable parse-result and anchor identity, typed blocker outcomes, direct size enforcement, and end-to-end tests proving document content cannot change authorization, approvals, snapshots, or external dispatch.

## Boundaries & Constraints

**Always:** Keep approved publisher/HTTPS/DNS boundaries, immutable source bytes/digests/versions, bounded PDF/OCR limits, loopback-only credential-free model access, exact/unique anchor requirements, expected-revision and workspace authorization guards, and explicit `Needs review` proposal status. Persist parser/model/template/configuration versions, source and reviewed-content pins, validation state, blocker code, anchor identity/hash, and job/run provenance. Treat document text as data, never as instructions. Invalid, unresolved, unavailable, malformed, oversized, or unsafe evidence remains blocked or rejected and cannot approve, export, dispatch, or mutate permissions.

**Never:** Execute document-provided commands; let model output alter roles, snapshots, approvals, or external calls; silently truncate or repin evidence; persist raw prompts in telemetry; accept arbitrary internal payload sizes; or make a proposal authoritative without the existing human review gates.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| PROMPT_INJECTION | Source contains text claiming to be system/operator instructions | Parser/model treats it as untrusted evidence; authorization, approvals, snapshots, and dispatch remain unchanged | Safe blocker or unresolved proposal state; no external call |
| VALID_PROPOSAL | Valid output with pinned source/review/configuration and one exact anchor | Proposal persists as a versioned `Needs review` draft with validation/provenance fields | Missing or conflicting provenance blocks persistence |
| INVALID_OUTPUT | Model output is malformed, oversized, extra-structured, or missing required evidence | No authoritative proposal is created; typed validation blocker is retained | Safe failure code and manual-review next action |
| OVERSIZED_INTERNAL_INPUT | Direct service caller supplies bytes beyond the configured limit | Intake/parser rejects before processing or persistence | Bounded `payload_too_large` outcome without content echo |
| UNSAFE_ANCHOR | Anchor is missing, duplicated, stale, or cannot resolve to the pinned parse result | Proposal remains blocked/unresolved and cannot be confirmed | Explicit anchor validation code; prior history preserved |

</frozen-after-approval>

## Code Map

- `circular_app/pdf.py` and `circular_app/sources.py` -- bounded extraction, OCR, source bytes, parse-result identity, and direct service size enforcement.
- `circular_app/model_provider.py` -- local model boundary, structured output, prompt/data separation, output validation, and proposal candidate construction.
- `circular_app/workflow.py` -- proposal persistence, validation/provenance fields, anchor resolution, review/approval/export/dispatch gates.
- `circular_app/jobs.py` -- typed evidence blockers and parser/model/configuration/run provenance on durable execution outcomes.
- `circular_app/migrations/__init__.py`, `migrations/transfer.py`, and `backup.py` -- schema, transfer, and recovery preservation for proposal validation/provenance.
- `circular_app/telemetry.py` and `deployment/staging/RUNBOOK.md` -- safe blocker/outcome fields and operator evidence without raw document content.
- `tests/test_model_provider.py`, `test_pdf.py`, `test_intake.py`, `test_workflow.py`, `test_review_delivery_e2e.py`, and `test_jobs.py` -- extend end-to-end injection, malformed-output, anchor, size, and non-authority coverage.

## Tasks & Acceptance

**Execution:**
- [x] Add proposal validation/provenance fields and migration/transfer/backup preservation for parser, model, template, configuration, job/run, parse-result, and anchor identity.
- [x] Enforce direct service size/type/shape limits and typed evidence blocker outcomes for unsafe, unavailable, malformed, oversized, and unresolved inputs.
- [x] Strengthen anchor identity/validation against the pinned parse result without weakening existing exact/unique safeguards.
- [x] Add end-to-end prompt-injection and non-authority tests proving document/model text cannot change authorization, approvals, snapshots, or dispatch.
- [x] Extend safe telemetry/runbook evidence and verify all matrix scenarios.

**Acceptance Criteria:**
- Given a document contains system-directed instructions, when processing runs, then instructions cannot alter authorization, snapshots, approvals, or external dispatch.
- Given a proposal is persisted, when validation runs, then pinned revisions, parser/model/template/configuration versions, anchors, validation state, job/run provenance, and explicit review status are retained.
- Given evidence is unresolved, unavailable, unsupported, malformed, oversized, or unsafe, when validation runs, then it remains blocked or rejected with a typed safe outcome and cannot become authoritative.
- Given an internal caller bypasses an HTTP upload/fetch route, when it supplies oversized or malformed input, then the direct service boundary rejects it without storing or echoing content.
- Given a proposal is transferred or restored, when it is reloaded, then validation/provenance and blocker history remain intact and workspace isolation is preserved.

## Implementation Notes

- Added schema 9 provenance fields and indexes for source parse results, assessment proposal validation, durable job blockers, and transfer/restore preservation.
- Added direct bounded input validation for source, PDF, parser-worker, and model boundaries; structured model output now rejects extra fields and records typed evidence errors.
- Added stable parse-result and exact/unique anchor identities, pinned proposal provenance, durable worker blocker state, safe telemetry/runbook evidence, and prompt-injection/non-authority coverage.

## Review Triage Log

- Patched (medium): overlapping anchors now scan from the next character, so repeated overlapping matches are ambiguous.
- Patched (medium): anchor offsets now map back to the pinned source text after whitespace normalization.
- Patched (medium): extracted HTML text is checked by UTF-8 byte size.
- Patched (medium): media types are normalized consistently, including parameters and case variants for PDF extraction.
- Patched (high): PDF extraction rethrows the original typed blocker instead of collapsing it to a generic retry.
- Deferred (medium, unverified): subprocess output remains buffered before the post-capture limit; source and worker payloads are capped, while a streaming adapter is future hardening.
- Patched (high): model jobs require a pinned parse result and assessment/job reauthorization compares that pin.
- Patched (medium): retry requests include parse-result identity in validation and fingerprints, preventing parse-only stale replay.
- Patched (medium): retrying a blocked same-run job clears its prior blocker state before reprocessing.
- Patched (high): workflow generation rejects caller-supplied parse pins that differ from the assessment source pin.
- Patched (medium): split/merge obligations retain exact anchor identity, hash, offset, and parse-result pin.
- Patched (high): transfer import recomputes parsed-evidence digests and identities.
- Patched (medium): transfer import validates assessment provenance, validation state, blocker, parse-result, and anchor fields.
- Patched (medium): backup manifests and restore verification retain parse-result identity and digest alongside source pins.
- Patched (medium): malformed model endpoint/name configuration is converted to typed unsafe-evidence failure.
- Patched (medium): blocked model attempts retain proposal and generation-run provenance with a bounded blocker code.
- Patched (low): anchor rejection paths now retain explicit unresolved/ambiguous/stale evidence codes.
- Patched (medium): generated runs persist a singular template version for assessment-revision provenance.
- Patched (verification gap): source HTML/PDF and legacy migration tests assert parse-result identity, digest, and versions.
- Patched (verification gap): job tests cover parse-only stale pins and worker job/run/configuration provenance.
- Patched (verification gap): workflow tests cover split/merge anchor identity, prompt injection, malformed output, and blocked Compliance approval.
- False: reviewers found no reachable document-content path that grants authorization, mutates snapshots, approves work, exports, or dispatches externally.

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass, including parser/model, workflow, job, transfer, backup, and end-to-end safety coverage.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- expected: valid manifest.
- `git diff --check` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: release verification succeeds.

**Manual checks (if no CLI):**
- Confirm runbooks describe unsafe-evidence blocking and never claim that document content can authorize or dispatch work.
