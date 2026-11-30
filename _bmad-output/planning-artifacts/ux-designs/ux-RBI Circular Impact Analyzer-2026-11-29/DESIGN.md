---
name: RBI Circular Impact Analyzer
description: Evidence-first workspace for reviewing regulatory change.
status: draft
updated: '2026-11-29'
sources:
  - "../../prds/prd-RBI Circular Impact Analyzer-2026-11-28/prd.md"
  - "../../prds/prd-RBI Circular Impact Analyzer-2026-11-28/RBI Circular Impact Analyzer — UX Strategy.md"
colors:
  canvas: '#F1F3F8'
  surface: '#FFFFFF'
  ink: '#182340'
  muted: '#495670'
  chrome: '#1C2846'
  line: '#D6DBE7'
  accent: '#3B3A8F'
  proposal: '#EEEDFA'
  focus: '#5748C2'
  warning: '#814507'
  warning-surface: '#FFF3D7'
  danger: '#A52536'
  success: '#196240'
typography:
  ui:
    fontFamily: "Inter, system-ui, sans-serif"
    fontSize: 14px
    lineHeight: 1.5
  heading:
    fontSize: 28px
    fontWeight: 700
  excerpt:
    fontFamily: "Georgia, serif"
    fontSize: 18px
    lineHeight: 1.65
rounded:
  sm: 4px
  md: 8px
  full: 9999px
spacing:
  '1': 4px
  '2': 8px
  '3': 12px
  '4': 16px
  '6': 24px
  '8': 32px
components:
  source-excerpt:
    background: '{colors.surface}'
    foreground: '{colors.ink}'
    padding: '{spacing.6}'
  proposal:
    background: '{colors.proposal}'
    foreground: '{colors.accent}'
    radius: '{rounded.md}'
  blocker:
    background: '{colors.warning-surface}'
    foreground: '{colors.warning}'
    padding: '{spacing.4}'
---
# RBI Circular Impact Analyzer

## Brand & Style

[ASSUMPTION] Use a desktop-first evidence workbench with slate navigation. Give quoted evidence the typography of a document and keep controls and decisions compact. Map the tokens to ReqAI if compatibility is confirmed.

## Colors

Use {colors.canvas} around work surfaces and {colors.surface} for reading and editing. Use indigo with a “Proposed” label for generated claims. Amber marks unresolved evidence. Red marks contradictions or failed actions. Green marks signed approvals and verified implementation, each with its own label. Use {colors.focus} for a visible focus outline.

## Typography

Use {typography.ui.fontFamily} for interface text and {typography.excerpt.fontFamily} for exact quotations. Use tabular numerals for comparable dates and counts.

## Layout & Spacing

Keep the selected entity, product and revision above the assessment tabs. Align a narrow outline, central source pane and obligation pane at wide widths. Stack them in reading order at narrow widths and keep links between claim and excerpt. Collapse wide matrix rows into labeled groups.

## Elevation & Depth

Separate panes with {colors.line}. Reserve elevation for temporary overlays.

## Shapes

Use {rounded.sm} for anchors and date tags, {rounded.md} for inputs and evidence groups, and {rounded.full} for assessment stage pills. Pair shape with text for each status family.

## Components

| Component | Visual treatment |
|---|---|
| Scope and revision bar | Entity and product selectors, working or approved revision, source and baseline versions |
| Source anchor and excerpt | Underlined link with version and location. Unresolved and unavailable anchors have explicit labels |
| Obligation and provenance | Separate structured fields. Proposal uses {colors.proposal} and a “Proposed” label. Human decisions carry actor and revision |
| Blocker | {colors.warning-surface}, with reason, affected scope, owner and next action |
| Coverage and implementation | Separate labels with document and shield markers |
| Date type | Explicit regulatory, scheme, internal, relative or unknown label |
| Approval and revision comparison | Show scope, blockers and evidence confirmations above the action. Signatures show reviewer and timestamp |
| Handoff row | Label CSV and gated Jira outcomes. An uncertain outcome names reconciliation as the next action |

[Assessment register prototype](mockups/index.html)

[Source review and approval mockup](mockups/review-workbench.html)

## Do's and Don'ts

Keep claims, excerpts and exact versions together. Keep “Covered in baseline”, “Verified” and “Exported (CSV)” distinct. Pair every color with visible text. The two UX specifications govern behavior and visual decisions when a mockup differs.

[Experience specification](EXPERIENCE.md)
