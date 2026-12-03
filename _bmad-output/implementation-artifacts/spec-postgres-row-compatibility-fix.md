---
title: 'Fix PostgreSQL scalar query compatibility'
type: 'bugfix'
created: '2026-12-03'
status: 'done'
route: 'oneshot'
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The PostgreSQL adapter returns mapping rows, but several scalar database reads still unpack rows as iterables. This makes production paths receive column names instead of values; CI currently fails when saving a new PostgreSQL source because its version is rejected as an invalid parse-result input.

**Approach:** Make scalar reads use explicit positional access at the PostgreSQL compatibility boundary and in affected application paths. Add regression coverage for the source-save path and retain mapping access for code that intentionally consumes named columns.

## Boundaries & Constraints

**Always:** Preserve SQLite behavior, workspace isolation, stable source versioning, and the existing PostgresRow mapping API. Keep the fix local and deterministic.

**Never:** Change database schema or migration history, alter parse identity validation, or change PostgresRow iteration semantics globally.

</frozen-after-approval>

## Implementation Notes

- Corrected scalar database reads to use positional indexing in the PostgreSQL-compatible paths for store initialization, source version allocation, workflow counters, and catalog revision allocation.
- Added a focused `PostgresRow` regression test that documents the intentional distinction between named mapping access and positional value access.
- Expanded the PostgreSQL integration contract to cover source version increments, catalog revision increments, and workflow scorecard reads.
- Corrected PostgreSQL `INSERT OR IGNORE ... RETURNING` translation so conflict handling appears before the returning clause, with a focused SQL translation regression test.
- Typed nullable PostgreSQL predicates at their call sites so `NULL` parameters remain inferable without changing SQLite semantics.
- Normalized the optional workflow history interval parameter to `NULL` instead of constructing the invalid `-None days` interval.
- Updated CI checkout depth so the diff-formatting step can resolve the push or pull-request comparison base.

## Review Triage Log

- `patch` — Adapter-only row coverage was too narrow; added a `PostgresConnection` scalar-query regression test.
- `patch` — Source-save regression coverage was missing; added same-URL version 1/version 2 assertions to the live PostgreSQL contract.
- `patch` — Catalog scalar reads lacked PostgreSQL coverage; added catalog revision create/update assertions to the live contract.
- `patch` — Workflow scorecard scalar reads lacked PostgreSQL coverage; added an assessment scorecard assertion to the live contract.
