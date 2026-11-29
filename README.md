# RBI Circular Impact Analyzer

A proposed workspace for Indian NBFC lending and UPI fintech teams to assess regulatory changes from selected RBI and NPCI publications. It helps Compliance and Product teams turn circulars into source-linked impact assessments and approved, Jira-ready work.

## How it works

1. Import a supported publication or PDF and pin the relevant entity, product, and requirements baseline.
2. Review proposed obligations, citations, exceptions, and dates against the source. Flag missing or conflicting evidence for review.
3. Assess applicability by entity and product. Record which requirements the baseline covers and track implementation evidence separately.
4. Have Compliance approve the assessment scope and Product approve the work batch. Export a scoped assessment report or Jira-ready CSV as applicable.

CSV is the planned MVP handoff. Direct Jira Cloud issue creation is a later, gated capability.

## Project status

The repository contains product planning artifacts and an interactive UX prototype. Application implementation is pending. To try the prototype, open the [review workbench](./_bmad-output/planning-artifacts/ux-designs/ux-RBI%20Circular%20Impact%20Analyzer-2026-11-29/mockups/review-workbench.html) in a browser. It uses a fictional circular to show how reviewers inspect a source excerpt and why a missing annexure can still block approval.

## Project documents

| Document | Contents |
| --- | --- |
| [Product requirements](./_bmad-output/planning-artifacts/prds/prd-RBI%20Circular%20Impact%20Analyzer-2026-11-28/prd.md) | Scope, approval rules, AI evidence requirements, pilot metrics, and go-to-market plan |
| [Epics and stories](./_bmad-output/planning-artifacts/epics.md) | Delivery backlog and acceptance criteria |
| [Architecture](./_bmad-output/planning-artifacts/architecture/architecture-RBI%20Circular%20Impact%20Analyzer-2026-11-29/ARCHITECTURE-SPINE.md) | Record ownership, versioned evidence, approval boundaries, and Jira retry handling |
| [Visual design](./_bmad-output/planning-artifacts/ux-designs/ux-RBI%20Circular%20Impact%20Analyzer-2026-11-29/DESIGN.md) and [experience specification](./_bmad-output/planning-artifacts/ux-designs/ux-RBI%20Circular%20Impact%20Analyzer-2026-11-29/EXPERIENCE.md) | UI patterns, workflows, and interaction states |
| [Sprint tracker](./_bmad-output/implementation-artifacts/sprint-status.yaml) | Story status and open readiness decisions |
