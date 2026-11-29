---
name: RBI Circular Impact Analyzer
type: architecture-spine
purpose: build-substrate
altitude: feature
paradigm: Hexagonal modular monolith
scope: Six PRD epics from source intake to gated Jira handoff
status: final
created: '2026-11-29'
updated: '2026-11-29'
binds: [Epic-1, Epic-2, Epic-3, Epic-4, Epic-5, Epic-6]
sources:
  - ../../prds/prd-RBI%20Circular%20Impact%20Analyzer-2026-11-28/prd.md
  - ../../epics.md
companions: []
---

# Architecture Spine — RBI Circular Impact Analyzer

## Design Paradigm

[ASSUMPTION] Use a hexagonal modular monolith for the analyzer. The web process and background workers share the same application commands and module contracts. Modules own their records and expose commands and read projections. Integrations sit behind ports. A standalone document-backed workflow is the initial deployment assumption pending ReqAI validation.

```mermaid
flowchart LR
    Web[Workspace UI and request adapters] --> App[Application commands and queries]
    Worker[Job runner] --> App
    App --> Domain[Sources, assessments, delivery and workspace modules]
    App --> Ports[Storage, parser, model and integration ports]
    Adapters[Provider adapters] --> Ports
```

## Invariants & Rules

### AD-1 — Record ownership

- **Binds:** Epics 1–6.
- **Prevents:** Conflicting writers and duplicate workflow state.
- **Rule:** Sources owns publication snapshots, parsed artifacts, and anchor resolution. Workspace owns membership, profiles, and baseline snapshots. Assessments owns obligations, applicability, gaps, evidence decisions, and approval transitions. Delivery owns story revisions, Jira mappings and handoff attempts. Delivery supplies the immutable story revision set for Product review. Assessments records the decision against that set and its assessment scope revisions. Cross-module writes use owner commands. Register, report, and history projections carry no write authority.

### AD-2 — Version-pinned evidence [ADOPTED]

- **Binds:** FR-01–FR-08, FR-14, FR-15.
- **Prevents:** Citations drifting and approved decisions silently picking up new inputs.
- **Rule:** Pin source, profile, and baseline versions per assessment revision. An anchor names the exact immutable original artifact or parse result, its typed locator and its matching excerpt or excerpt hash. A parse result records the source version it was derived from. Store original content and provenance separately from parser output. Reprocessing creates a new parse result and leaves existing anchor targets available under retention policy. Compare publication content hashes within workspace scope. Changes to a known publication create a distinct version. Dates carry kind, scope, evidence and precision. A derived date also carries its rule and known trigger. Unknowns carry a reason.

### AD-3 — Recoverable processing and evidence-grounded proposals

- **Binds:** FR-01–FR-05, FR-07, FR-09, FR-15, NFR-03–NFR-07.
- **Prevents:** Retries replacing reviewed material and generated text acquiring authority.
- **Rule:** Queue durable processing stages keyed by workspace, pinned inputs, stage, and run configuration. Persist progress and outcomes. Record parser, model, and template versions where used. Retries resume failed stages and preserve completed human edits. Workers append immutable proposal versions against the input revision and expected reviewed-content version. A retry reuses the run identity. An intentional rerun gets a new identity. Only an authorized review command can apply a proposal, using the reviewed-content version guard. Validate output shape and anchor resolution before review. A resolvable anchor still requires Compliance confirmation of material regulatory meaning. Missing or conflicting evidence produces an explicit review item. The model receives scoped evidence and returns data only. Intake and parsing treat content as untrusted and enforce publisher allowlists, redirect validation, and file limits.

### AD-4 — Scope and revision gates

- **Binds:** FR-05, FR-10, FR-11, FR-12, FR-14, FR-15.
- **Prevents:** Approval replay across entities, batches, or material revisions.
- **Rule:** Key Compliance approval by immutable entity and product scope revision. A material change advances the affected scope revision. Partial approval and unrelated changes leave other scope decisions unchanged. A material blocker prevents approval of its affected scope. Separable scopes require recorded rationale. Product approval must reference current Compliance decisions for every included scope and the exact story revision set. Enforce distinct approvers in pilot workspaces. Serialize approval, material changes, and handoff authorization against the same revision guard. Assessments owns the approved revision and eligible-scope check used by all handoff callers. Record immutable decisions and audit events with the transition. Historical approvals remain readable under retention policy. Reports require current Compliance approval for included scope, with the additional Product gate pending. CSV and direct Jira require current Product approval and validated mapping.

### AD-5 — Delivery identity and external writes

- **Binds:** FR-09, FR-11, FR-12, FR-13, FR-14.
- **Prevents:** Duplicate Jira issues, wrong-project retries, and stale exports.
- **Rule:** Keep a stable story ID across revisions. Bind each approved handoff to exact story and assessment revisions and a mapping snapshot. Audit CSV exports and protect formula-like cells while preserving multiline data. For direct Jira, persist one creation intent per workspace, Jira site, canonical project ID, and stable story ID before calling the provider. Mapping and issue type changes retain the same intent and correlation key. A previously attempted story moved to another project or site requires explicit disposition of its prior intent before a new creation can be authorized. Under the revision guard, atomically verify eligibility and claim the creation intent for dispatch. That claim is the authorization cutoff for the single in-flight attempt. Subsequent revocation blocks new dispatches and retries. A timeout after the claim is uncertain until reconciled. Serialize attempts by creation intent. Record success, definite failure, or uncertain outcome per story. Hold uncertain attempts until provider evidence or an authorized operator decision with recorded evidence confirms an existing issue or establishes that retry is safe. An inconclusive lookup keeps the attempt on hold. Preserve and reconcile in-flight outcomes and flag them for review after a material change. Later changes flag affected stories and preserve external references. P1 requires representative Jira contract, access, and recovery tests before enablement.

### AD-6 — Authorization and trust boundaries [ADOPTED]

- **Binds:** All epics, NFR-01–NFR-04.
- **Prevents:** Cross-tenant access and authority gained through links, job execution, or provider output.
- **Rule:** Every application command and query carries verified workspace context and enforces applicable entity and role access. Project reports and exports from authorized scopes. Derived artifacts retain their originating workspace and included entity scopes. Recheck current access to those scopes and their source evidence when serving derived artifacts or running queued work. Expired evidence resolves to an unavailable state with no fallback to a newer version. Encrypt storage and transport. Keep scoped, revocable Jira credentials server-side. Provider adapters act only on authorized application requests.

### AD-7 — Deployment and release isolation [ASSUMPTION]

- **Binds:** NFR-01, NFR-02, NFR-05, NFR-07, PRD §11.
- **Prevents:** Pilot records or integrations leaking into other environments and worker failures blocking interactive review.
- **Rule:** Separate development, test, and pilot or production data and credentials. Run interactive requests and recoverable parsing or model work in separately configurable processes. Keep transactional workflow state in a relational store and versioned document bytes in access-controlled object storage. Use representative fixtures for nonproduction verification. Document region, backups, restoration, deletion and provider terms before using production data.

### AD-8 — Operational telemetry and evidence lifecycle

- **Binds:** FR-14, NFR-02, NFR-06, NFR-07, PRD §11.
- **Prevents:** Raw documents appearing in operational logs and derived records bypassing retention.
- **Rule:** Store sensitive provenance and review history under workspace permissions. Keep document excerpts and PRD text out of standard telemetry. Record identifiers, stage durations, outcome codes, and the event metadata needed for pilot measurement. Track active analyst and reviewer effort, including corrections and repeat reviews, separately from elapsed assessment time and job duration. Apply configured retention and deletion to originals, parsed artifacts, indexes, model drafts, and audit data under the applicable policy. Disable customer content use for training by default.

## Consistency Conventions

| Concern | Convention |
|---|---|
| Identifiers | Distinguish stable aggregate IDs, immutable version IDs, and integration attempt IDs. All externally supplied IDs resolve through workspace authorization. |
| Time | Audit instants use UTC. Source dates retain original precision and stated time zone when available. Internal targets remain separately typed. |
| Failure | Use structured failure codes for review blockers, retryable failures, and uncertain provider writes. Show the affected stage or scope and next valid action. |
| Concurrency | Mutations validate the expected working revision. Commit state and audit decisions in the same transaction. Durable workers record the outbound intent and guarded dispatch claim before external writes. |

## Structural Seed

```mermaid
flowchart LR
    U[Reviewer or administrator] --> W[Web application]
    W --> R[(Workflow state, audit and durable jobs)]
    Q[Background worker] --> R
    W --> O[(Private versioned artifacts)]
    Q --> O
    Q --> P[Publisher, parser and model adapters]
    Q --> J[Jira Cloud adapter, gated P1]
    W --> B[ReqAI baseline adapter, conditional]
```

## Capability → Architecture Map

| Capability | Owner | Governing decisions |
|---|---|---|
| Epic 1. Intake and inspection | Sources | AD-1, AD-2, AD-3, AD-6 |
| Epic 2. Cited obligations and dates | Assessments with Sources | AD-1–AD-4 |
| Epic 3. Applicability and gaps | Assessments with Workspace | AD-1–AD-4, AD-6 |
| Epic 4. Approval, register and audit | Assessments | AD-1, AD-4, AD-6, AD-8 |
| Epic 5. Stories and exports | Delivery with Assessments | AD-1, AD-3–AD-6, AD-8 |
| Epic 6. Direct Jira | Delivery | AD-4–AD-8 |

## Deferred

- **Bootstrap.** Confirm ReqAI integration boundaries and team stack before implementation. For a standalone Python deployment, evaluate the Django 5.2 LTS `startproject` scaffold. Pin supported runtime and framework patches in the bootstrap story after confirmation. [Django support policy](https://www.djangoproject.com/download/) · [Django 5.2 tutorial](https://docs.djangoproject.com/en/5.2/intro/tutorial01/)
- **Provider and deployment details.** Select hosting, region, identity integration, queue, object store, parser, OCR and model provider through SaaS and partner requirements. Confirm retention, backup and restore objectives before external pilot data.
- **Launch and review policy.** Confirm supported entity categories, document limits, benchmark must-catch set, blocking criteria and additional Product approval for assessment reports before the relevant release gate.
- **Detailed contracts.** Define wire schemas, migrations, user experience details, and provider limits in the affected stories against these invariants. Direct Jira stays gated until mapping and reconciliation behavior are verified for partner configurations.
