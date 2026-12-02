---
title: 'Preview and validate the Jira field mapping'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '27102f7768d649bcd3df81cea90cd9f3e69af0bc'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-5-context.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Jira preview currently validates an environment mapping only while constructing a single story payload. It does not provide a workspace-scoped, revision-pinned preview of the approved batch, does not expose per-field diagnostics, and does not apply the formula/unsafe-markup policy consistently before a later dispatch can reuse the mapping.

**Approach:** Add a protected Product mapping flow that reads the current enabled Jira target, current approved assessment revision, and configured mapping; validates every active story without external writes; renders the exact normalized per-story payload and safe field diagnostics; and persists an immutable mapping/preview snapshot bound to workspace, target, assessment revision, story revisions, and request identity.

**Approved decisions:** Workspace-wide Product administrators preview and validate while Operations may only read safe snapshots; mappings are workspace-owned immutable revisions with environment defaults only as initial input; bounded read-only Jira metadata validates custom-field types and values; formula markers are neutralized and markup is converted to safe ADF text while preserving multiline content; and preview covers the complete current approved active batch.

## Boundaries & Constraints

**Always:** Require current workspace authorization, current Compliance and Product approvals, an enabled/current Jira integration, and an exact assessment revision. Validate the complete active batch with per-field codes; include title, description, scope, acceptance criteria, source/gap links, owner, and configured custom fields. Use one shared normalization policy for Jira preview and CSV export: formula-like values are neutralized, markup is represented as safe text/ADF text, multiline values are preserved, and no raw credentials, documents, prompts, or provider responses enter snapshots, telemetry, or UI. Persist immutable mapping/preview evidence with UTC time, actor, request, target revision, mapping revision, assessment revision, and safe outcomes; any later target, mapping, story, approval, or access change makes the snapshot stale.

**Never:** Create, edit, delete, or lookup Jira issues during preview; preview an unapproved or cross-workspace assessment; silently fall back to legacy environment-only mapping or a newer assessment revision; disclose secret values, headers, raw provider payloads, document excerpts, or unsafe HTML; allow a partial preview to authorize dispatch; or make preview an approval or dispatch command.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| APPROVED_BATCH | Current enabled target, approved assessment, active stories, valid mapping | Exact normalized payload per story plus immutable snapshot | No Jira write; snapshot is marked usable only while pins remain current |
| FIELD_FAILURES | Missing, unsupported, invalid, or unavailable required/custom field | Batch is ineligible with story/field diagnostics and no dispatch authority | Preserve prior snapshot; return safe typed codes |
| UNSAFE_VALUES | Formula-like text, HTML/markup, multiline or empty mapped values | Formula is neutralized, markup becomes safe text, multiline is retained | Unsupported values block the affected field/batch without echoing unsafe content |
| STALE_INPUT | Target, mapping, story, approval, access, or assessment revision changes | Existing snapshot remains immutable and is reported stale | Require a new preview against the current pins |
| UNAUTHORIZED | Non-Product, scoped, cross-workspace, or unapproved caller | No payload or mapping metadata is disclosed | Generic authorization denial |

</frozen-after-approval>

## Code Map

- `circular_app/delivery.py` -- reuse `JiraConfig`, `JiraClient.preview`, `adf`, `safe_cell`, `JIRA_MAPPING_FIELDS`, and add shared normalization, mapping validation, typed metadata checks, and safe per-field diagnostics.
- `circular_app/workflow.py` -- reuse `active_stories`, `linked_gap_ids`, approval/revision guards, and owner-command mutation patterns; do not weaken dispatch/retry behavior.
- `circular_app/__main__.py` and `circular_app/workspace.py` -- add protected mapping settings/preview rendering and keep current CSRF, workspace, Product, and escaped-output conventions.
- `circular_app/migrations/__init__.py`, `migrations/transfer.py`, and `backup.py` -- persist and transfer immutable workspace-scoped mapping/preview snapshots with stale pins and no secrets/content.
- `circular_app/telemetry.py` -- emit only mapping revision, target/assessment revision, counts, and safe outcome codes.
- `tests/test_delivery.py`, `tests/test_review_delivery_e2e.py`, `tests/test_workflow.py`, `tests/test_migrations.py`, `tests/test_isolation.py`, and new mapping tests -- cover exact previews, safety normalization, diagnostics, stale pins, authorization, transfer, and no-write guarantees.

## Tasks & Acceptance

**Execution:**
- [x] `circular_app/delivery.py` -- implement shared safe normalization, mapping/schema validation, and exact per-story preview diagnostics -- make preview and CSV obey one safety contract.
- [x] `circular_app/migrations/__init__.py`, `migrations/transfer.py`, and `backup.py` -- add immutable mapping/preview snapshot storage and safe workspace transfer -- preserve evidence without credentials or document content.
- [x] `circular_app/workflow.py` -- add current approval/target/mapping pin checks for batch preview -- prevent stale or unauthorized preview reuse.
- [x] `circular_app/__main__.py`, `workspace.py`, and `telemetry.py` -- expose protected preview/settings actions and bounded evidence -- keep operators informed without leakage.
- [x] Tests -- cover the matrix, per-field failures, formula/markup normalization, custom types, stale input, cross-workspace denial, transfer, and no external writes -- protect the dispatch boundary.

**Acceptance Criteria:**
- Given a current eligible approved batch, when preview is requested, then every active story returns the exact normalized Jira payload including scope, links, owner, acceptance criteria, and custom fields without an issue request.
- Given a required or custom field is missing, invalid, unsupported, or unavailable, when validation runs, then the batch is ineligible with per-story/per-field safe diagnostics and no dispatch authority.
- Given formula-like or markup-bearing content, when preview or CSV export runs, then the shared safety policy neutralizes or represents it as safe text, preserves multiline values, and never exposes unsafe markup.
- Given the preview snapshot or any target, mapping, story, approval, or access pin changes, when a consumer requests the snapshot, then it is reported stale and a new preview is required.
- Given a caller lacks Product authority or workspace access, when preview is requested, then no payload, mapping, or assessment content is disclosed.

## Implementation Notes

- Added a workspace-scoped immutable mapping revision and immutable preview snapshot pair; environment mapping is captured only when no workspace mapping exists.
- Preview requires current Product workspace-wide authority, current Compliance/Product approvals, an enabled valid target, and the exact assessment revision. It performs only bounded Jira metadata GET calls and never issue search/create calls.
- Jira payloads and CSV values now share safe markup/formula normalization; custom fields are checked against bounded Jira metadata and return per-story/per-field diagnostics.
- Snapshot reads recompute target, mapping, assessment/story, approval, and access pins so prior evidence becomes stale without mutation. Transfer and backup include the new workspace-owned tables.
- Preview outcomes emit only safe identifiers, revisions, counts, eligibility, and request correlation; rendered output is escaped.

## Verification Evidence

- `python3 -m unittest discover -s tests` -- 243 tests passed, 1 skipped.
- `python3 -m compileall -q circular_app deployment scripts tests` -- passed.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- passed.
- `git diff --check` -- passed.

## Spec Change Log

## Review Triage Log

- `medium / patch` — Reviewers found that existing Jira handoff routes ignored the saved workspace mapping. The route now overlays the current workspace mapping for workspace-wide Product contexts while preserving the legacy environment mapping for scoped handoffs.
- `medium / defer` — Reviewers found that dispatch does not consume an immutable preview snapshot or make snapshot eligibility its authorization source. This story intentionally keeps preview a pure projection and does not turn it into a dispatch command; snapshot-bound dispatch belongs in the subsequent delivery story.
- `medium / patch` — Reviewers found that `JiraIntegrationError` from the new preview action could escape as a server error. The route now returns a safe 422 response and emits only the bounded failure code.
- `high / patch` — Reviewers found that local analyst contexts were not explicitly rejected by the reader helper. Reader authorization now checks role and workspace-wide scope after context resolution.
- `medium / patch` — Reviewers found that scoped audit readers could receive another entity's snapshot payload. Scoped readers are now denied; only workspace-wide Product/Audit contexts can read mapping evidence.
- `medium / patch` — Reviewers found that mapping revisions omitted request identity. The immutable mapping schema, transfer shape, and inserts now persist a bounded request ID.
- `medium / patch` — Reviewers found numeric, array, option, user/group, and allowed-value validation gaps. Numeric values are finite-only; arrays honor item types and allowed values; unsupported identity types block safely; and malformed or unbounded provider metadata blocks validation.
- `medium / patch` — Reviewers found that the accepted synthetic `links` mapping source was never populated. It now derives safe source/gap link text from the prepared story.
- `low / patch` — Reviewers found that invalid due dates remained in payloads after diagnosis. Invalid dates are now excluded from the normalized payload.
- `medium / patch` — Reviewers found that missing summary, description, acceptance, and unmapped required fields were collapsed into imprecise diagnostics. Each affected field now receives its own code and message.
- `medium / patch` — Reviewers found that malformed linked-gap data could abort a batch. Link construction now handles stories without gap identifiers safely.
- `medium / patch` — Reviewers found that stale snapshots retained only the original eligibility bit. Snapshots now expose a derived `usable` bit, and UI decisions use it.
- `medium / patch` — Reviewers found that corrupted immutable JSON evidence defaulted to empty values. Mapping and preview decoders now fail closed with a safe corruption error.
- `medium / patch` — Reviewers found that PostgreSQL backfill could replay existing triggers, especially for partially provisioned schemas. Backfill now skips existing triggers and only adds missing compatibility objects.
- `medium / patch` — Reviewers found that transfer validation accepted unconstrained nested snapshot content. Transfer validation now bounds depth/count/string size and rejects secret, credential, prompt, source-text, and provider-response keys.
- `low / defer` — Reviewers noted that Operations has no snapshot listing/filtering surface. The current story provides protected opaque-ID reads; discoverability/listing is deferred to the operator evidence story.
- `low / false` — The claim that no custom-field type tests existed was disproved by the focused mapping tests, which cover unavailable and unsupported types, immutable storage, transfer, and no-write behavior.
- `low / false` — The claim that membership changes were compared against the stale caller context was corrected by passing the revalidated reader context into snapshot staleness evaluation.

## Design Notes

The preview must be a pure projection: local story data plus provider metadata already validated by Story 5.1. It may validate field metadata through bounded GET calls, but it must not use Jira issue search or creation as a proxy for mapping validity.

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass, including mapping, workflow, migration, isolation, and route coverage.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- expected: valid manifest.
- `git diff --check` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: release verification succeeds.

**Manual checks (if no CLI):**
- Confirm preview performs no Jira issue endpoint calls and snapshot/telemetry/UI contain only safe IDs, counts, revisions, codes, and normalized payload fields.
