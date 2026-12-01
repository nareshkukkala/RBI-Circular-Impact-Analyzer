---
title: 'Verify releases and recover through rollback'
type: 'feature'
created: '2026-12-01'
status: 'done'
route: 'dispatch'
baseline_commit: '266a10b9ce401c8e7221a1e10e8b0005f0d8b6fb'
review_loop_iteration: 0
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-1-context-phase2.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-1-2-package-and-pin-the-production-runtime.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-1-3-deploy-an-isolated-staging-environment.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The repository has a pinned production runtime and an isolated staging deployment definition, but release validation and rollback are still operator memory. A bad artifact or health regression could be promoted without a repeatable gate or a proven return to a known-good application/configuration pair.

**Approach:** Add GitHub Actions release checks that exercise the locked runtime, full test suite, compilation, packaged WSGI import, staging-manifest preflight, dependency integrity, and safe source checks. Add a rollback runbook and automated contract tests that require immutable artifact/configuration pairing, preserve data resources, stop promotion before destructive actions, and verify health, authorization, audit, and representative workflow behavior after recovery.

**Decisions:** Use GitHub Actions because the repository's configured origin is GitHub. Keep CI offline-deterministic where possible and use the checked-in lock files for networked installation. Rollback is a controlled CloudFormation/ECS application rollback using the previous immutable image digest and the exact previously approved non-secret parameters; it must not delete or replace staging data stores or execute automatically from CI.

## Boundaries & Constraints

**Always:** Run checks on pull requests and the protected default branch; fail closed on test, build, dependency, manifest, WSGI, or security-contract failures; keep secret values out of logs and artifacts; retain the previous artifact/configuration pair; require explicit release-owner approval before a rollback change set is executed; record safe commit, digest, stack, probe, and correlation identifiers.

**Never:** Push images, deploy AWS resources, execute change sets, rotate or print credentials, delete databases/buckets/keys, bypass authorization, use mutable image tags, or claim live rollback evidence from a unit test or CI run.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|----------------------------|----------------|
| RELEASE_PASS | Pull request or protected-branch commit with supported Python and locked inputs | All required checks pass and the artifact/configuration evidence is safe to promote | No promotion side effect occurs in CI |
| RELEASE_FAIL | Test, compile, lock, package, WSGI, manifest, or secret-contract check fails | Workflow is red and release remains blocked | Logs contain safe failure context without secret values |
| ROLLBACK | Current staging release fails probes or representative checks | Operator prepares a change set restoring the previous immutable digest and matching configuration | No change set executes automatically; data resources remain retained |
| ROLLBACK_VERIFY | Previous pair is running | Liveness/readiness, authorization, audit, and representative workflow checks pass | Failed recovery blocks promotion and records a correlation ID |

</frozen-after-approval>

## Code Map

- `.github/workflows/` -- GitHub Actions entry point; currently absent and must be added without provider deployment steps.
- `pyproject.toml`, `requirements-prod.lock`, `requirements-build.lock`, `runtime.txt` -- pinned package/build inputs and supported Python range from Story 1.2.
- `tests/test_packaging.py`, `tests/test_runtime.py`, `tests/test_staging_deployment.py` -- reusable package, WSGI, probe, and staging-boundary checks.
- `circular_app/wsgi.py`, `circular_app/config.py`, `circular_app/__main__.py` -- production callable and fail-closed runtime/probe behavior that must remain unchanged.
- `deployment/staging/template.json`, `deployment/staging/validate.py`, `deployment/staging/RUNBOOK.md` -- staging resource contract, offline preflight, and deployment evidence already established by Story 1.3.
- `README.md` -- operator-facing install, WSGI, staging, and release documentation.

## Tasks & Acceptance

**Execution:**
- [x] `.github/workflows/ci.yml` -- run the locked build/test/package/WSGI/manifest/dependency/security contract checks on pull requests and the protected default branch.
- [x] `scripts/verify_release.py` -- provide a safe, deterministic release verification entry point that validates the packaged callable and deployment contract without deploying or printing secrets.
- [x] `deployment/staging/ROLLBACK.md` and `README.md` -- document explicit rollback preparation, approval, execution, verification, evidence, and data-preservation gates.
- [x] `tests/test_release.py` -- test release-check commands, immutable digest/configuration pairing, no-execute behavior, data-resource retention, and safe failure output.

**Acceptance Criteria:**
- Given a pull request or release candidate, when CI runs, then tests, compilation, locked build/dependency checks, security-contract checks, production WSGI import, and staging-manifest preflight all execute and a failed check blocks the workflow.
- Given an approved release candidate, when a rollback is required, then the runbook identifies the previous immutable artifact/configuration pair and prepares a non-executing change set without deleting data resources.
- Given a rollback change set is executed by an authorized operator, when recovery verification runs, then probes, authorization, audit visibility, and a representative synthetic workflow pass before promotion resumes.

## Implementation Notes

- Added a GitHub Actions matrix for CPython 3.10–3.13 that installs only the hash-enforced build and production locks, runs focused/full tests, compiles all source areas, performs offline staging preflight, and invokes the release gate without AWS or image-push permissions.
- Added `scripts/verify_release.py` to validate lock/metadata alignment, secret-contract markers, the staging manifest, CI side-effect boundaries, an isolated built-wheel WSGI import, and external rollback-pair integrity using safe code-only failures.
- Added the rollback runbook and README operator guidance for previous immutable artifact/configuration pairing, non-executing change-set preparation, explicit release-owner approval, retained data resources, and post-recovery probe/auth/audit/representative-flow checks.
- Added generated-artifact ignore rules so local wheel/build verification leaves no untracked build output.

## Spec Change Log

## Review Triage Log

| Verdict | Finding | Evidence / route |
|---|---|---|
| medium / patch | CI's `git diff --check` did not specify a changed range. | The workflow now selects the pull-request base or push-before SHA and checks that range. |
| high / patch | Rollback did not compare the pair image digest with the configuration parameter's image. | Validation now requires `ArtifactImageUri` in the external parameter object and compares it byte-for-byte with the pair artifact URI. |
| medium / patch | Rollback accepted arbitrary parameter names that could carry secrets. | Validation now uses the CloudFormation parameter allowlist, scalar-only values, sensitive-name rejection, and newline rejection. |
| defer | A self-supplied pair can change both its parameter file and recorded digest without proving approval provenance. | Offline validation proves integrity and safety shape; trusted release-history/signature evidence requires the external release system and is recorded in `deferred-work.md`. |
| medium / patch | Lock-file options were silently ignored. | Only the checked-in `--only-binary=:all:` option is accepted; other options fail closed. |
| medium / patch | Lock validation accepted alternate hashes or extra entries. | Release verification now compares the complete expected lock lines and exact hashes. |
| medium / patch | GitHub Actions dependencies used mutable tags. | Checkout and setup-python actions are pinned to full commit SHAs and the contract test enforces that shape. |
| defer | Offline secret scanning cannot detect every arbitrary high-entropy literal. | Contract scanning covers deployment/runbook surfaces and known markers; dedicated release scanning is recorded as deferred work. |
| medium / patch | Rollback guidance lacked actual change-set inspection. | The runbook now describes the change set, writes resource actions to a temporary file, and fails on delete/replace of retained data resources before approval. |
| defer | Live rollback authorization, audit, representative-flow, and provider evidence cannot be supplied by local tests. | The runbook now provides concrete probe/auth/local-contract commands; live AWS rehearsal remains explicit release-owner evidence. |
| medium / patch | Malformed retained-resource elements could escape safe validation. | Every retained-resource element must be a string before set and marker checks. |
| medium / patch | Non-string parameter-file references could raise a raw type error. | The validator checks the reference type before constructing a path. |
| medium / patch | Rollback could use an artifact from an unintended ECR account. | The artifact account must equal the staging account in the approved parameter object. |
| medium / patch | Shell expansion could corrupt parameter values containing spaces or special characters. | The runbook uses a `mapfile` array and quoted `--parameter-overrides` arguments; newline values are rejected. |
| medium / patch | Rollback probes could target the wrong origin. | Recovery begins by rerunning the staging preflight with the approved origin/account values before live probes. |
| medium / patch | The edge reviewer independently reported mutable action tags. | Carried by the SHA pin patch and the workflow-contract assertion. |
| medium / patch | Secret-looking keys and nested parameter values were insufficiently guarded. | Carried by the parameter allowlist and scalar-only validation; arbitrary nested structures are rejected. |
| defer | Recovery verification is not a live provider rehearsal in this workspace. | This is the same external AWS evidence boundary recorded above; local tests remain contract tests, not live claims. |
| medium / patch | Prepared rollback safety was represented only by retained-resource strings. | The runbook now inspects actual CloudFormation change-set action/replacement fields before approval. |
| medium / patch | CI contract did not require hash-enforced pip installation. | The contract now requires both exact `--require-hashes` install commands. |
| medium / patch | CI contract did not require the full test suite. | The contract now requires `python -m unittest discover -s tests` in addition to focused checks. |
| high / patch | The verification reviewer independently reported image/configuration digest mismatch. | Carried by the image comparison patch and regression test. |
| medium / patch | The verification reviewer independently reported arbitrary nested secret values. | Carried by the parameter allowlist/scalar-only patch. |

## Verification

**Commands:**
- `python3 -m unittest tests.test_release tests.test_packaging tests.test_runtime tests.test_staging_deployment` -- expected: release, package, runtime, and staging contract checks pass.
- `python3 -m unittest discover -s tests` -- expected: full suite passes.
- `python3 scripts/verify_release.py` -- expected: `RELEASE_VERIFY_OK` with dependency, package, WSGI, staging, security, and CI checks.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: no compilation errors.
- `git diff --check` -- expected: no whitespace errors.

**Results:** Focused release/package/runtime/staging tests passed (32 tests); the full suite passed (115 tests); the local release gate returned `RELEASE_VERIFY_OK`, including isolated wheel/WSGI import and rollback-contract checks; compilation and `git diff --check` passed. GitHub Actions and live AWS rollback execution remain provider/operator evidence, not local claims.
