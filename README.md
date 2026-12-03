# RBI Circular Impact Analyzer

A proposed workspace for Indian NBFC lending and UPI fintech teams to assess regulatory changes from selected RBI and NPCI publications. It helps Compliance and Product teams turn circulars into source-linked impact assessments and approved, Jira-ready work.

## How it works

1. Import a supported publication or PDF and pin the relevant entity, product, and requirements baseline.
2. Review proposed obligations, citations, exceptions, and dates against the source. Flag missing or conflicting evidence for review.
3. Assess applicability by entity and product. Record which requirements the baseline covers and track implementation evidence separately.
4. Have Compliance approve the assessment scope and Product approve the work batch. Export a scoped assessment report or Jira-ready CSV as applicable.

CSV is the planned MVP handoff. Direct Jira Cloud issue creation is a later, gated capability.

## Project status

The repository contains a local assessment application, product planning artifacts, and an interactive UX prototype. To try the prototype, open the [review workbench](./_bmad-output/planning-artifacts/ux-designs/ux-RBI%20Circular%20Impact%20Analyzer-2026-11-29/mockups/review-workbench.html) in a browser. It uses a fictional circular to show how reviewers inspect a source excerpt and why a missing annexure can still block approval.

## Project documents

| Document | Contents |
| --- | --- |
| [Product requirements](./_bmad-output/planning-artifacts/prds/prd-RBI%20Circular%20Impact%20Analyzer-2026-11-28/prd.md) | Scope, approval rules, AI evidence requirements, pilot metrics, and go-to-market plan |
| [Epics and stories](./_bmad-output/planning-artifacts/epics.md) | Delivery backlog and acceptance criteria |
| [Architecture](./_bmad-output/planning-artifacts/architecture/architecture-RBI%20Circular%20Impact%20Analyzer-2026-11-29/ARCHITECTURE-SPINE.md) | Record ownership, versioned evidence, approval boundaries, and Jira retry handling |
| [Visual design](./_bmad-output/planning-artifacts/ux-designs/ux-RBI%20Circular%20Impact%20Analyzer-2026-11-29/DESIGN.md) and [experience specification](./_bmad-output/planning-artifacts/ux-designs/ux-RBI%20Circular%20Impact%20Analyzer-2026-11-29/EXPERIENCE.md) | UI patterns, workflows, and interaction states |
| [Sprint tracker](./_bmad-output/implementation-artifacts/sprint-status.yaml) | Story status and open readiness decisions |

## Run the local application

The packaged runtime supports CPython 3.10 through 3.13 (`>=3.10,<3.14`).
The repository validation runtime is recorded in [`runtime.txt`](./runtime.txt).

```sh
python3 -m circular_app
```

Open the loopback address printed in the terminal. Sign in as `analyst` to register an official URL or upload a PDF. The register preserves the original file and its content hash. Uploads are labeled customer-supplied, with publisher verification marked unverified. Open a stored PDF and select **Extract PDF text**. Scans may require Poppler and Tesseract. On macOS install both with `brew install poppler tesseract`.

Select **Open assessment workspace** to create a scoped assessment from a saved source version. Use **Profiles and baselines** to save versioned profiles, Markdown or PDF baselines, or manual feature inventories. Select the saved versions when creating an assessment, or paste a baseline directly. Generate extractive obligation candidates or add exact quotations manually. For optional local model proposals, set `RBI_MODEL_ENABLED=1` and `RBI_MODEL_NAME` for an installed Ollama model on loopback. Model candidates still require cited evidence and human review. Review applicability, dependencies, dates, gaps, and implementation evidence. Use the separate `compliance` and `product` credentials printed at launch for their review actions. A separate browser profile makes switching HTTP Basic credentials easier. Current approvals unlock the scoped report and Jira-ready CSV. The working report policy requires Compliance approval. Set `RBI_REPORT_PRODUCT_APPROVAL=1` to require Product approval as well. The default follows the current working policy while the PRD decision is open. A CSV mapping can be configured via the `RBI_CSV_MAPPING` JSON environment setting and checked with **Preview Jira-ready CSV**.

Install Ollama from the official installer or your platform package manager, then ensure the `ollama` command is on `PATH`. To start Ollama automatically and run a safe structured-output probe, use `python3 scripts/ollama_local.py --probe`. The helper defaults to `llama3.2:3b`, pulls it only when explicitly run, and accepts `--model MODEL --no-pull` for an already-installed model. On this machine, `qwen2.5:1.5b` also passes the probe and produces an anchored candidate: `python3 scripts/ollama_local.py --model qwen2.5:1.5b --probe`. To launch the app with the same settings, append a command after `--`, for example `python3 scripts/ollama_local.py --model qwen2.5:1.5b -- python3 -m circular_app --accounts /absolute/path/accounts.json`. The helper starts only a loopback Ollama service and never changes approval or citation behavior. If a custom local port is needed, pass `--base-url http://127.0.0.1:11435`; the helper propagates that port to the service and pull command.

Direct Jira is disabled by default. For a validated development/test destination, set `RBI_JIRA_ENABLED=1` and provide `RBI_JIRA_BASE_URL`, `RBI_JIRA_EMAIL`, `RBI_JIRA_API_TOKEN`, `RBI_JIRA_PROJECT`, and `RBI_JIRA_ISSUE_TYPE` in the local environment. Managed staging/production consumers must instead receive `RBI_JIRA_CREDENTIALS_JSON` and `RBI_JIRA_CREDENTIAL_VERSION` through provider-native secret injection; raw token variables are rejected. Writes also require `RBI_WORKSPACE_URL`, the deployed HTTPS workspace origin used for evidence links. Product can preview one approved story and explicitly dispatch an individual story or the approved batch. If the destination requires custom fields, list them in `RBI_JIRA_REQUIRED_FIELDS` and map them to supported story fields with a JSON object in `RBI_JIRA_FIELD_MAPPING`, for example `{"customfield_123":"owner"}`. Uncertain outcomes must be reconciled before any retry. Configured live Jira behavior remains unverified.

This build uses SQLite in one loopback workspace. Use **Pilot scorecard** to record de-identified benchmark observations. Actual pilot results, hosted tenant isolation and operational controls remain pending.

For named accounts, start with `python3 -m circular_app --accounts /path/to/accounts.json`. Keep the file outside the repo with restricted file permissions. Each entry has a unique `name`, a `role` of `analyst`, `compliance`, `product`, or `audit`, a password of at least 12 characters, and `entities` as an array of exact entity names or `null` for workspace-wide access. Hosted accounts may also set `identity` to the verified Cognito `sub` (or verified Cognito username) that maps to the named account. Workspace-wide analysts provision assessments and catalogs. Scoped accounts can open only granted assessments and their source history. Audit accounts see approved revisions and their associated sources. Set `RBI_AUDIT_RETENTION_DAYS` to restrict the period visible to audit accounts. Database retention and purge are operator tasks and require an approved customer policy.

## Hosted identity configuration

Staging and production use AWS Cognito OIDC. Set `RBI_ENVIRONMENT=staging` or `production`, `RBI_AUTH_MODE=oidc`, `RBI_OIDC_PROVIDER=cognito`, the environment-specific HTTPS `RBI_OIDC_ISSUER`, `RBI_OIDC_AUDIENCE`, and (optionally) same-origin `RBI_OIDC_JWKS_URL`. The default JWKS endpoint is `<issuer>/.well-known/jwks.json`. Set `RBI_OIDC_REVOCATION_FILE` to an absolute, shared durable denylist path; a missing or unreadable denylist fails authentication closed. A denylist may be a JSON array of Cognito subjects, identity references, or token `jti` values; it is reloaded for each request so deprovisioning takes effect immediately.

The application accepts only signed `RS256` bearer tokens whose Cognito issuer, audience/client ID, expiry, token use, required subject, and JWKS key match the configured environment. Invalid, expired, unsupported, unmapped, and revoked identities receive a generic `401`; bearer values and claims are never logged. The verified subject is mapped to the durable workspace membership table; the existing named-account mapping is used only to bootstrap compatible Story 3.1 deployments. Active role and exact entity grants are resolved on every request, so grant changes and deactivation take effect without restart. Workspace-wide Compliance or Product administrators can use **Workspace Settings** to map a pre-created Cognito subject, update grants, deactivate, or reactivate a membership. Every change creates an immutable version and audit event with actor, reason, issuer, workspace, and request ID. Authentication and membership telemetry contains only a hashed identity reference, outcome, request ID, and UTC timestamp.

Membership onboarding deliberately stops at mapping a pre-created Cognito identity. Cognito invitation delivery, MFA policy, live tenant provisioning, shared durable revocation, and production evidence remain operator/provider responsibilities and are not claimed by local tests. The membership snapshot is included in workspace transfer and backup/restore; operators must continue to protect exported snapshots and their separate backup authentication key.

Local Basic authentication remains available only when the environment is `development` or `test` and `RBI_AUTH_MODE=local` (the local application command uses this mode). Staging and production fail startup when hosted-identity settings are missing or when local mode is requested. Keep Cognito user pools, app clients, account mappings, denylist, database, object storage, and credentials separate between staging and production. Live staging evidence must prove valid-token access, generic denial for malformed/expired/wrong-scope/unsupported-algorithm tokens, immediate revocation, correct named-account/entity authorization, and redacted authentication logs before identity enablement is claimed.

## Production WSGI runtime

The development command above uses Python's `wsgiref` server for local work only; do not expose it as a production edge. Run a supported WSGI server against `circular_app.wsgi:app` with these required environment variables:

### Clean installation and package build

Use a supported CPython environment and install the checked-in build and production inputs before installing the local package. Both lock files are hash-enforced; a changed or missing artifact hash must fail the installation.

```sh
python3 -m venv .venv
. .venv/bin/activate
python --version  # must be CPython 3.10, 3.11, 3.12, or 3.13
python -m pip install --require-hashes -r requirements-build.lock
python -m pip install --require-hashes -r requirements-prod.lock
python -m pip install --no-deps --no-build-isolation .
python -m pip wheel --no-deps --no-build-isolation . --wheel-dir dist
```

The package metadata rejects Python versions below 3.10 or at least 3.14. The production lock installs Gunicorn, the pinned PostgreSQL driver, and the pinned S3 SDK/binary dependencies; do not add runtime dependencies without pinning and hashing them.


## Release verification

The isolated staging CloudFormation boundary is documented in the [staging runbook](./deployment/staging/RUNBOOK.md) and is constrained to AWS `ap-south-1`, immutable image digests, and staging-only secret references.

Pull requests and pushes to the protected `main` branch run the locked release gate in [`.github/workflows/ci.yml`](./.github/workflows/ci.yml). The gate installs only the hashed build and production lock files, builds the package without dependency resolution, runs the full test suite, compiles application/deployment/script/test code, imports `circular_app.wsgi:app` from the built wheel, validates the staging manifest, and runs the security contract checks. It never pushes an image, deploys AWS resources, executes a change set, or prints secret values.

Run the same deterministic release check locally after installing the locked inputs:

```sh
python3 scripts/verify_release.py
```

The command prints only `RELEASE_VERIFY_OK` or a safe failure code. A successful result is evidence that the artifact and deployment contracts are internally consistent; it is not live AWS deployment, probe, authorization, audit, or rollback evidence.

## Rollback

Use the [staging rollback runbook](./deployment/staging/ROLLBACK.md) when a staging release fails probes or representative synthetic checks. Rollback restores a retained previous `@sha256` image digest together with the exact previously approved non-secret configuration parameter file. Validate the external pair before creating a CloudFormation change set:

```sh
python3 scripts/verify_release.py --rollback-pair /secure/release-history/staging-previous-pair.json
```

The validator prepares evidence only; it cannot execute a change set. An authorized release owner must review and explicitly execute the change set after confirming that the database, bucket, and encryption key are preserved. Record safe commit, image, configuration, stack, probe, change-set, and correlation identifiers, and keep credentials, tokens, request bodies, and document content out of the evidence.

### WSGI validation

With valid production variables set, check the packaged callable without serving traffic:

```sh
gunicorn --check-config circular_app.wsgi:app
```

The same callable is used to run the production server:

```sh
export RBI_DATA_DIR=/srv/rbi-circular-impact-analyzer
export RBI_ACCOUNTS_FILE=/etc/rbi-circular-impact-analyzer/accounts.json
export RBI_ENVIRONMENT=production
export RBI_AUTH_MODE=oidc
export RBI_OIDC_PROVIDER=cognito
export RBI_OIDC_ISSUER=https://cognito-idp.ap-south-1.amazonaws.com/PRODUCTION_USER_POOL_ID
export RBI_OIDC_AUDIENCE=PRODUCTION_APP_CLIENT_ID
export RBI_OIDC_REVOCATION_FILE=/srv/rbi-circular-impact-analyzer/revoked-identities.json
export RBI_AUDIT_RETENTION_DAYS=30 # optional, 1–9999
export RBI_ARTIFACT_BUCKET=rbi-analyzer-production-example
export RBI_ARTIFACT_KMS_KEY_ID=arn:aws:kms:ap-south-1:444455556666:key/production-example
gunicorn circular_app.wsgi:app
```

`RBI_DATA_DIR` must be an existing absolute directory and `RBI_ACCOUNTS_FILE` an existing absolute JSON file in the named-account format above. Development/test may use SQLite and a protected local artifact root. Staging/production require the managed secret contract, a provider-injected PostgreSQL URL, and private encrypted object storage; they never fall back to SQLite, local storage, fixture credentials, or another environment. Invalid paths, accounts, storage configuration, or retention settings fail startup without generating or printing credentials. The production boundary emits JSON request events without request bodies, document text, passwords, or provider tokens.

Retention evaluation is explicit and workspace-scoped. Supply an approved policy such as `{"default_days":365,"artifact_days":{"source-original":730,"source-parsed":365}}` through `RBI_RETENTION_POLICY_JSON`, then run `python3 -m circular_app.retention --sqlite /absolute/path/workspace.sqlite3 --dry-run`. After reviewing the content-free summary, use `--confirm-purge` for deletion. Assessment references, approval/export history, pinned revisions, and unresolved integrations are held; storage failures are deferred for retry. The command records only counts, safe digests/keys, and reasons. A real customer schedule, legal holds, and managed purge-runtime permissions remain release-owner evidence rather than defaults.

## Transactional database migrations

Production uses the managed PostgreSQL 16 and private versioned object-storage paths represented by staging; local development remains SQLite with a protected local artifact root. The versioned migration runner owns the complete transactional schema and records its applied version before readiness succeeds. Use `python3 -m circular_app.backup create` and `restore` with the provider-injected `RBI_BACKUP_HMAC_KEY` secret for local/CI integrity-manifested workspace drills; see the [migration runbook](./deployment/migrations/RUNBOOK.md) for apply, validate, backup, restore, rotation, and SQLite-to-PostgreSQL transfer procedures. The production binding matrix and operator-only evidence requirements are in [deployment/production/SECRETS.md](./deployment/production/SECRETS.md). Do not enable traffic after a partial migration or repair one by dropping tables.

Terminate TLS at an approved reverse proxy or managed ingress before this WSGI server. Do not expose Gunicorn directly to an untrusted network; HTTP Basic credentials and workspace traffic must stay on encrypted transport.

Unauthenticated probes are available at `GET /health/live` and `GET /health/ready`. Liveness reports process availability; readiness checks database access and returns `503` with `{"status":"unavailable"}` when it cannot access the database. Every response includes a bounded `X-Request-ID`; a valid incoming value is propagated and an invalid or missing value is replaced.

```sh
python3 -m unittest discover -s tests
```
