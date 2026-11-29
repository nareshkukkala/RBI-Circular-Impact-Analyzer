# Architecture rubric and PRD reconciliation

Verdict: Suitable for technical planning after the dispatch and evidence-anchor contracts are clarified.

| Priority | Finding | Correction |
|---|---|---|
| High | AD-4 and AD-5 require a revision check before Jira dispatch. The boundary still allows a check-to-send race with revocation or a material revision. | Make the atomic guarded transition to a recorded dispatch attempt the authorization cut-off. Block further handoff or retries on stale approval and reconcile any request already dispatched. Apply the same explicit cut-off to publication of an export artifact. |
| High | AD-2 pins a source version and allows multiple parse results. A citation to extracted text could resolve against either result. | Name the immutable original or parse artifact and a typed location in each anchor. When the cited excerpt comes from extracted text, include the exact parse version and preserve that target under retention policy. |
| Medium | AD-4 says exact scope and revision. The PRD also allows a blocked scope to share an assessment with an eligible scope. Review and reporting can diverge if one implementation treats scope approval as assessment-wide. | Specify that an approval covers only the recorded entity and product scope, governing evidence revisions, and action. Batch approval validates every included scope. A partial approval leaves other scopes unchanged. |
| Medium | The pilot success metrics require active analyst and reviewer time, including correction and re-review. Generic events and stage telemetry may yield only processing time or elapsed time. | Include a privacy-preserving active-effort measurement contract for the pilot, with the collection method agreed before measurement. |

The six PRD epics and major cross-cutting constraints are represented in the spine. No parent architecture or application code was present in the inspected workspace. Framework and provider choices remain deferred and should be confirmed during bootstrap. Approval policy for the assessment report, evaluation criteria, and production data governance remain open as stated in the PRD.
