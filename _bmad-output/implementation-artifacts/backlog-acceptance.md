# Backlog Acceptance

Done indicates local acceptance. Review indicates implementation exists with remaining acceptance evidence. Fixture tests do not establish production readiness.

| Story | Status | Evidence or remaining check |
| --- | --- | --- |
| 1.1 Official circular registration | Done | Live end-to-end RBI import passed through the application using `https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12960` with the available system CA bundle. The app persisted RBI issuer, submitted/publisher URL, SHA-256, parse status `Text available`, and extracted official content; negative URL, redirect, timeout, size and access controls remain covered by tests. |
| 1.2 PDF upload and versioning | Done | Uploaded provenance, unchanged-content deduplication, changed-content versioning, and recorded extraction failure with retry passed. |
| 1.3 Inspect source and gaps | Done | Temporary local acceptance with the 22-page downloaded NPCI PDF passed: Safari rendered the protected source page and inline PDF, preview and original bytes matched, all 22 pages extracted via OCR, page/section anchors rendered, and ambiguous annexure coverage warnings were surfaced. |
| 2.1 Draft cited obligations | Done | Extractive candidates and invalid-anchor gates pass. Live Ollama `qwen2.5:1.5b` verification produced 2 anchored candidates from the representative obligation fixture; the instruction-like fixture produced no candidates, and all observed output remained `Needs review` with no approval or dispatch action. |
| 2.2 Correct and disposition clauses | Done | Edit, split, merge, disposition, versioned generation records, and invalid citation review gates. Late drafts preserve existing approvals. |
| 2.3 Source relationships and dates | Done | Version links, unresolved dependencies, typed dates and cited calendar-day calculation. Other relative rules remain unresolved for review. |
| 3.1 Versioned profiles | Done | Reusable profiles preserve scoped business and ownership facts with immutable versions. |
| 3.2 Product baseline inventory | Done | Markdown, PDF and manual inventory implementations. Tests verify pinned versions continue to show the same text after catalog edits. |
| 3.3 Scoped applicability | Done | Role and entity facts, source rationale, explicit exclusions and ambiguity dispositions. Compliance confirms the result. |
| 3.4 Gap mapping | Done | Many-to-many rows carry exact evidence where required, decision and destination. Exclusions require Compliance confirmation. |
| 3.5 Implementation evidence | Done | Artifact reference, owner and date, independent pending and verified states. |
| 4.1 Assign scoped review | Done | Named assignments, triage and missing-information ownership gates verified through authenticated requests. |
| 4.2 Approve or return scope | Done | Separate eligible and blocked scopes, explicit date disposition, named approval and rationale. |
| 4.3 Assessment register | Done | Filters for issuer, reference, entity, product, owner, state, gap and date. The register distinguishes internal and sourced dates and lists scope blockers. |
| 4.4 Compare revisions | Review | Immutable snapshots, history comparison, scoped access and audit visibility cutoff verified locally. Hosted retention and purge policy remain open. |
| 5.1 Draft delivery stories | Done | Editable requirements, explicit behavior provenance, source and gap links, grouping and splitting, and unsupported behavior flagged before approval. |
| 5.2 Approve delivery batch | Done | Distinct named Product approval, current Compliance approval, date and test criteria checks, and invalidation by material change. |
| 5.3 Approved scoped report | Done | Authenticated JSON export, approved-work projection, evidence and revision metadata, and export audit. The additional Product gate is configurable pending policy confirmation. |
| 5.4 Jira CSV preview and export | Done | Mapping validation, formula protection, multiline fields, stable IDs, pinned evidence links, and stale-export flags. Representative partner Jira import remains an MVP release check. |
| 5.5 Pilot evidence | Review | Metadata-only observations and workspace activity counters pass locally. Populate measured benchmark and design-partner results. |
| 6.1 Jira configuration and preview | Review | Disabled-by-default gate and mapping preview verified with fixtures. Confirm deployed HTTPS origin and a Jira test project's fields and access. |
| 6.2 Jira creation and reconciliation | Review | Fixture batch verifies partial success, retry of definite failure, and no retry after an inconclusive search. Validate against a real Jira test project. |
