---
title: 'Manage secrets and credential rotation'
type: 'feature'
created: '2026-12-02'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '2010ded047649fd0745906c5c7c682ff3d3b8694'
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-3-context.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/planning-artifacts/phase-2-epics.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/spec-3-3-enforce-isolation-across-application-and-background-access.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The deployment has secret references and redacted application telemetry, but credential consumers still read some values directly from process environment or operator files, and there is no complete rotation, revocation, missing-secret, or leak-scan contract. In particular, Jira credentials, database/storage fallbacks, backup keys, unused secret injection, and provider-side evidence are not governed by one production boundary.

**Approach:** Establish a managed-secret contract for every selected credential consumer, fail closed when a required secret is missing or inaccessible, remove unused secret materialization, and provide a repeatable rotation procedure with safe verification. Add deterministic leak checks for repository/runtime/backup/audit surfaces and document the provider-side evidence that requires an authorized staging operator.

**Decisions:** Use provider-native ECS secret injection with controlled force-new-deployment and verification rather than runtime secret refresh. Bring all operational credentials under the contract: hosted OIDC/accounts, database, artifact storage, Jira, and backup HMAC. Add a provider-neutral deterministic scanner with no new dependency, while documenting provider-side image, log, backup, and live rotation evidence as operator checks.

## Boundaries & Constraints

**Always:** Keep staging and production secret namespaces, accounts, databases, object stores, keys, identities, and integrations separate. Use least-privilege workload identity and secret references without defaults. Never print or persist secret values, tokens, passwords, database URLs, provider responses containing credentials, or raw secret payloads. Rotation must apply a new credential before the old one is revoked, or fail closed with a safe code; dependent operations must not silently fall back to local/test credentials. Preserve Story 3.1 identity/revocation semantics, Story 3.3 authorization boundaries, artifact encryption/integrity, and disabled staging Jira.

**Never:** Put secret values in source, images, CloudFormation parameters, workspace records, audit history, backups, or standard telemetry; broaden an IAM role for convenience; mutate live AWS resources from tests; or claim live provider rotation/evidence without an authorized staging run.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| REQUIRED_SECRET_AVAILABLE | Valid environment-specific reference resolves to the selected credential | Consumer starts or performs the operation with the managed value | Secret value never appears in logs or returned data |
| SECRET_MISSING_OR_DENIED | Required secret reference is absent, malformed, inaccessible, or wrong-account | Startup/operation fails closed; no local fallback is selected | Safe configuration/provider error with correlation ID only |
| ROTATED_CREDENTIAL | New secret version is published while old version remains temporarily valid | Replacement task/configuration uses the new version; verification can distinguish versions without exposing values | Keep old credential until verified, then revoke through operator procedure |
| OLD_CREDENTIAL_REVOKED | Consumer still has an old value after the rotation cutover | New requests/jobs fail safely or use the new credential; no retry leaks the old value | Bounded retry/health failure and safe operational signal |
| LEAK_SCAN | Source, image manifest, logs, telemetry, backup, transfer, or audit fixture contains a marker or credential-like value | Scan blocks release or reports a safe finding without echoing the value | Redacted path/category only |

</frozen-after-approval>

## Code Map

- `circular_app/config.py:20-122` and `circular_app/wsgi.py:13-45` -- runtime configuration and production app construction; remove unsafe production fallbacks and preserve fail-closed startup errors.
- `circular_app/staging_entrypoint.py:15-82` -- materializes staging account/OIDC secrets and removes temporary values; extend cleanup/consumer rules without retaining secret payloads.
- `deployment/staging/template.json:48-70,327-356` -- secret parameters, execution/task roles, and web/worker secret injection; enforce least privilege, remove unused injections, and keep `NoEcho` references.
- `deployment/staging/validate.py:30-234` and `tests/test_staging_deployment.py:35-260` -- static secret-reference, account, task-boundary, and redaction checks; extend them for rotation contract and role/resource separation.
- `circular_app/delivery.py:147-172` and `README.md:41` -- Jira credential consumer; route the selected secret contract through this boundary without changing content-safety/idempotency behavior.
- `circular_app/identity.py:108-165,292-298` -- current revocation reload/atomic-write behavior; preserve it and integrate only the selected credential lifecycle.
- `circular_app/backup.py:113-124`, `circular_app/migrations/transfer.py`, and `deployment/migrations/RUNBOOK.md:51-72` -- external backup HMAC/integrity boundary; apply the selected scope and rotation evidence without exposing bundle content.
- `circular_app/telemetry.py:11-55`, `scripts/verify_release.py:136-156`, `.github/workflows/ci.yml:46-104`, and runtime/backup tests -- redaction and release checks; add deterministic leak-scan coverage and safe findings.

## Tasks & Acceptance

**Execution:**
- [x] Define one managed-secret contract and selected retrieval/rotation model for each in-scope consumer.
- [x] Enforce production/staging fail-closed behavior and remove unused or overly broad secret injection/IAM access.
- [x] Move selected Jira/database/storage/OIDC/account/backup consumers behind the contract without changing authorization or content-safety rules.
- [x] Add deterministic leak scanning for selected source, artifact, log, telemetry, backup, transfer, and audit surfaces.
- [x] Add rotation/missing/revoked-secret tests and update staging/migration/rollback runbooks with operator-only live evidence steps.

**Acceptance Criteria:**
- Given a selected production operation and a valid environment-specific secret reference, when the operation starts, then it uses the managed credential through least-privilege access and emits no secret value.
- Given a required secret is missing, inaccessible, malformed, or from the wrong environment, when startup or the dependent operation runs, then it fails closed without selecting SQLite, local storage, fixture credentials, or another environment’s secret.
- Given a new credential version is published, when the documented rotation procedure runs, then new tasks/consumers use the new version, the old credential is revoked only after verification, and failures produce safe operational evidence.
- Given source, artifacts, logs, telemetry, backups, transfers, and audit fixtures are scanned, when a credential-like value is detected, then the release/scan fails without echoing the value.

## Implementation Notes

- Added `circular_app.secrets` for environment-bound, provider-injected values, versioned rotation ordering, and safe failure codes; staging/production now require managed PostgreSQL and encrypted object storage with no local fallback.
- Routed managed Jira JSON credentials and backup HMAC through the contract, removed unused staging application/database secret materialization, and constrained ECS secret access to selected consumers.
- Added `circular_app.leak_scan` and `scripts/scan_leaks.py`; findings expose only surface category/path/line and never matched values.
- Documented force-new-deployment rotation, verify-before-revoke, rollback, and provider-side evidence requirements in staging and migration runbooks.

## Review Triage Log

- Patched: environment-bound secret ARN/account/region validation and exact ECS secret-to-consumer mappings; added negative tests for cross-account, cross-region, wrong-environment, and unexpected-reference cases.
- Patched: migration startup now shares the managed database/encrypted-storage fail-closed guard with runtime startup; added missing-storage and canonical-environment tests.
- Patched: execution-role/KMS policy validation rejects wildcard or cross-environment access and checks each task's allowed secret set.
- Patched: rotation evidence now records only provider version/deployment/health identifiers and enforces verify-before-revoke; runbooks include force-new-deployment, verification, rollback, and revocation ordering.
- Patched: leak scanning now covers JSON, binary markers, image manifests, artifacts, logs, telemetry, backups, transfers, and audit fixtures without echoing matches; CI/release gates invoke it.
- Patched: staging-entrypoint and managed-startup tests exercise the contract and negative paths.
- Deferred by design: live AWS Secrets Manager/ECS/Jira/database/backup rotation, provider log/image/backup inspection, and production binding evidence require an authorized operator; no live evidence is claimed by this story.

## Verification

**Commands:**
- `python3 -m unittest discover -s tests` -- expected: all tests pass, including secret/rotation/leak-scan coverage.
- `python3 -m compileall -q circular_app deployment scripts tests` -- expected: success.
- `python3 -m json.tool deployment/staging/template.json >/dev/null` -- expected: valid manifest.
- `git diff --check` -- expected: success.
- `python3 scripts/verify_release.py` -- expected: `RELEASE_VERIFY_OK`.

**Manual checks (if no CLI):**
- Verify the staging runbook identifies rotation owner, old/new credential cutover, force-new-deployment, rollback, and provider-side evidence without recording values.
