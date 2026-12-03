# Staging deployment runbook

This runbook describes the controlled staging boundary for the RBI Circular Impact Analyzer. It is an operator procedure, not an authorization to create AWS resources. Run it only from the separate staging AWS account in `ap-south-1`; never substitute production account IDs, origins, certificates, buckets, queues, or secret ARNs.

## Preflight

- Confirm the AWS caller is the staging account and the region is `ap-south-1`:

  ```sh
  aws sts get-caller-identity --query Account --output text
  aws configure get region
  ```

- Build the Story 1.2 image and pass its immutable ECR digest as `ArtifactImageUri`. Do not pass a mutable tag.
- Create staging-only Secrets Manager secrets for JSON accounts, database, OIDC configuration, and Jira sandbox credentials. The database secret must expose a `url` JSON key for the PostgreSQL adapter. The OIDC secret must contain only staging JSON configuration with `issuer`, `audience`, and a shared durable `revocation_file` path, plus optional `jwks_url`; it must point to the staging Cognito user pool. The Jira secret must contain only the provider-injected JSON credential object expected by `RBI_JIRA_CREDENTIALS_JSON`. Pass only their ARNs; never put secret values in this repository or a parameter file. Jira remains disabled for dispatch until a later story, but its settings validation receives only the provider-resolved credential contract.
- Confirm `StagingBucket` is private, versioned, and KMS-encrypted. The task receives it as `RBI_ARTIFACT_BUCKET` and the staging KMS key as `RBI_ARTIFACT_KMS_KEY_ID`; verify object keys remain under the workspace prefix and cross-environment reads are denied.
- Run retention only from an authorized purge runtime after the customer policy is approved. Supply `RBI_RETENTION_POLICY_JSON` and execute `python3 -m circular_app.retention --sqlite /absolute/path/workspace.sqlite3 --dry-run` for evaluation; after reviewing the content-free summary, use `--confirm-purge` for deletion. The application ECS task role does not receive object-delete permission.
- Confirm the ACM certificate, Route 53 hosted zone, staging origin, production account ID, and production origin are different and approved.
- Confirm the staging Cognito issuer, app-client audience, JWKS endpoint, and revocation denylist are distinct from production. Do not claim hosted identity is enabled from the template alone; the signed-token and revocation probes below require live staging evidence.
- Confirm the worker command resolves to the pinned durable worker entrypoint: `python -m circular_app.worker`. Queue messages contain only job, run, workspace, stage, and idempotency references.

## Validate and preview

```sh
export AWS_REGION=ap-south-1
export STACK_NAME=rbi-analyzer-staging
export TEMPLATE=deployment/staging/template.json
aws cloudformation validate-template \
  --template-body file://$TEMPLATE \
  --region "$AWS_REGION"

# Run the offline preflight after exporting the same staging-only values used by the change set.
export RBI_DATA_DIR=/tmp/rbi-staging-preflight
export RBI_ACCOUNTS_FILE=/tmp/rbi-staging-accounts.json
install -d -m 700 "$RBI_DATA_DIR"
install -m 600 /dev/null "$RBI_ACCOUNTS_FILE"
export RBI_ENVIRONMENT=staging
export RBI_SECRET_NAMESPACE=staging
export RBI_SECRET_CONTRACT_VERSION=1
export RBI_SECRET_ROTATION_MODE=force-new-deployment
export RBI_STAGING_ACCOUNT_ID=111122223333
export RBI_PRODUCTION_ACCOUNT_ID=444455556666
export RBI_STAGING_ORIGIN=https://staging.example.test
export RBI_PRODUCTION_ORIGIN=https://app.example.test
export RBI_STAGING_ACCOUNTS_SECRET_ARN=arn:aws:secretsmanager:ap-south-1:111122223333:secret:staging-synthetic-accounts
export RBI_STAGING_DATABASE_SECRET_ARN=arn:aws:secretsmanager:ap-south-1:111122223333:secret:staging-synthetic-db
export RBI_STAGING_OIDC_SECRET_ARN=arn:aws:secretsmanager:ap-south-1:111122223333:secret:staging-synthetic-oidc
export RBI_JIRA_SANDBOX_ALLOWLIST=https://sandbox.atlassian.net
export RBI_JIRA_SECRET_REFERENCE=staging-jira
export RBI_JIRA_CREDENTIAL_VERSION=staging-v1
export RBI_STAGING_DEPLOY_APPROVAL=approved
python3 -m deployment.staging.validate
```

Create a change set with placeholders replaced by staging values. Keep the parameter file outside the repository and do not include secret values:

```sh
aws cloudformation deploy \
  --stack-name "$STACK_NAME" \
  --template-file "$TEMPLATE" \
  --region "$AWS_REGION" \
  --capabilities CAPABILITY_IAM \
  --no-execute-changeset \
  --parameter-overrides \
    ArtifactImageUri=ACCOUNT.dkr.ecr.ap-south-1.amazonaws.com/rbi-analyzer@sha256:IMAGE_DIGEST \
    StagingDeploymentApproval=approved \
    StagingEnvironmentMarker=staging \
    StagingAccountId=STAGING_ACCOUNT_ID \
    ProductionAccountId=PRODUCTION_ACCOUNT_ID \
    StagingOrigin=https://staging.APPROVED_DOMAIN \
    ProductionOrigin=https://APPROVED_PRODUCTION_DOMAIN \
    StagingAccountsSecretArn=STAGING_ACCOUNTS_SECRET_ARN \
    StagingDatabaseSecretArn=STAGING_DATABASE_SECRET_ARN \
    StagingOidcSecretArn=STAGING_OIDC_SECRET_ARN \
    StagingJiraCredentialsArn=STAGING_JIRA_CREDENTIALS_ARN \
    StagingJiraSandboxAllowlist=https://sandbox.atlassian.net \
    StagingJiraReference=staging-jira \
    StagingJiraCredentialVersion=STAGING_JIRA_CREDENTIAL_VERSION \
    CertificateArn=STAGING_CERTIFICATE_ARN \
    StagingHostedZoneId=STAGING_HOSTED_ZONE_ID \
    WorkerCommand=python,-m,circular_app.worker
```

Review the change set for the staging account, `Environment=staging` tags, private service subnets, encrypted storage, separate web/worker services, and the HTTPS listener. Do not execute a change set that contains production resources or secret values.

## Deploy and verify

After the change set is approved, execute it through the normal release authority. Then verify the outputs and probes:

```sh
aws cloudformation execute-change-set --stack-name "$STACK_NAME" --change-set-name CHANGE_SET_NAME --region "$AWS_REGION"
export STAGING_ORIGIN=https://staging.APPROVED_DOMAIN
curl --fail --silent --show-error "$STAGING_ORIGIN/health/live"
curl --fail --silent --show-error "$STAGING_ORIGIN/health/ready"
```

For the hosted-identity probe, use a staging Cognito token signed by the configured pool and verify the following without recording the token: a valid token reaches only its active workspace membership and exact entity grants; a pre-created Cognito subject can be added by an authorized workspace administrator in **Workspace Settings**; membership changes are visible on the next request; deactivation and an unassigned identity receive a generic `401`; malformed, expired, wrong-issuer/audience, unsupported-algorithm, and revoked tokens also receive generic `401`; and authentication/membership events contain only safe identity references, outcomes, request IDs, and timestamps. Add the subject or token `jti` to the staging denylist, repeat the request, and confirm denial on the next request. Repeat the same checks with production configuration only after its separate identity and data boundary is approved. Cognito invitations, MFA configuration, shared durable revocation, and live tenant evidence remain operator-owned checks.

Expected probe responses are status `200`; readiness must become `503` with `{"status":"unavailable"}` when the database/schema dependency is unavailable. Confirm HTTP redirects to HTTPS, Gunicorn is not publicly reachable, Jira remains disabled, and logs contain only safe IDs, stages, durations, and outcomes.

## Security acceptance gate

Before pilot sign-off, run the complete security acceptance matrix through the protected release checklist. The matrix must cover authentication, grants, links, objects, exports, jobs, secrets, and cross-tenant boundaries, including authorized, revoked, stale, forged-scope, and denied paths. A mandatory control failure, missing result, disclosure, or cross-tenant success blocks the checklist; review the safe control code, owner, next action, and correlation ID only.

Deterministic local evidence and provider-backed evidence are separate evidence modes. Local tests do not claim live OIDC, AWS, queue, object-store, secret-provider, or external-integration proof. For staging/provider evidence, record only the validated provider evidence ID, operator reference, issued time, and safe signature metadata; never copy tokens, credentials, document text, request bodies, or provider responses. Reconcile the immutable manifest/results after transfer or restore. Release exceptions and any final production authorization remain owned by Story 6.4 and its approved release authority.

## Recovery and pilot performance gate

Before controlled-pilot sign-off, record a verified recovery/performance acceptance through the protected release checklist. The recovery evidence must include RPO (target `24h`), RTO (target `4h`), restore integrity, readiness/failure-injection outcome, operator action, owner, remediation, and a safe correlation ID. The processing evidence must include the representative text-circular cohort, draft p50/p95 (target p95 `<=300s` for sources up to 30 pages and baselines up to 150 pages), queue-delay p50/p95, failure/error numerator and denominator, retry numerator and denominator, manual-review numerator and denominator, and scan classification. The minimum draft cohort is two; an undersized or unavailable cohort is incomplete, never zero or passing.

Queue delay and manual-review rate are report-only until an approved release policy defines blocking thresholds. Readiness probes and failure-injection results are required, but this story does not invent an uptime SLO. Label deterministic local evidence separately from staging/provider evidence; local SQLite, fixture, or synthetic-load results do not claim managed PostgreSQL, object-store, AWS, or production behavior. A target miss, failed integrity/readiness check, missing recovery step, or unavailable mandatory metric blocks the checklist with its safe code, owner, remediation, and correlation ID. Story 6.4 owns any time-bounded exception and final release authorization.

## Controlled pilot release decision

The protected /pilot/release-checklist surface is also the record-only release ledger. Prepare a decision only after the current scenario, security, recovery/performance, integration, and audit projections are present. The prepared record binds the checklist fingerprint, exact workspace/entity scope, labelled evidence references, risks, rollback criteria, environment, actor identity, request/correlation IDs, and a production-blocked state.

Record attestations sequentially as authenticated, immutable role decisions:

1. Compliance records the evidence and risk acceptance.
2. Product records the exact pilot scope and product risk acceptance.
3. Operations records operational readiness and rollback ownership.

Operations may approve only after all three attestations exist and every mandatory checklist blocker is absent or covered by a valid, unexpired exception. An exception must name its authenticated owner and role, rationale, compensating control, risk treatment, rollback criteria, correlation ID, and expiry. Expired, malformed, cross-workspace, or unowned exceptions never authorize release. Approval is idempotent and concurrency-safe; a changed checklist fingerprint or stale revision is a conflict.

All decisions and actions are append-only. Use the record-only actions approve, reject, rollback, and withdraw to preserve actor, reason, environment, correlation, exact scope, external-write-stop confirmation, and recovery/rollback evidence. These actions do not execute a rollback, grant production access, stop a provider, or create an external write. Production remains blocked until the approved release authority separately performs the operator-owned cutover.

## Jira sandbox configuration

Jira sandbox configuration is workspace-scoped and available only to a workspace-wide Product administrator at `/settings/jira`. Provide an HTTPS `*.atlassian.net` site that is present in the explicit `RBI_JIRA_SANDBOX_ALLOWLIST`, the project key, the issue type, and the opaque provider secret reference. The application resolves the matching provider-injected credential and `RBI_JIRA_CREDENTIAL_VERSION` server-side; never enter, print, or copy a Jira token, authorization header, request body, or provider response.

Save creates a disabled immutable revision. Validate only performs bounded read-only calls for site identity, project identity, issue-type availability, and `CREATE_ISSUES`/`BROWSE_PROJECTS` permission evidence. A failed or stale validation cannot be enabled, and no validation path calls `/rest/api/3/issue`. Review the settings status and audit history for the safe code, canonical IDs, credential version, and UTC validation time. Redact any evidence that contains more than these normalized fields.

Run the Story 3.3 isolation evidence before pilot sign-off:

```sh
python3 -m unittest tests.test_isolation
```

The evidence must cover two logical workspaces using the same database, identical source bytes, separate entity grants, catalog and pilot ownership, generic cross-workspace denials, active-workspace selection, forged artifact scopes, and membership revocation. Durable submissions serialize only `BackgroundAuthorizationEnvelope.as_dict()` plus opaque job/stage references; before every stage the worker reauthorizes it against current membership and the pinned entity/revision. Record only the test result, safe request/correlation ID, denial code, stage, retry count, and recovery action; never record document text, raw artifact keys, token values, prompts, or job payloads.

For worker restart or queue redelivery, allow the lease to expire or run `python -m circular_app.worker --recover`, then verify the incomplete stage is reclaimed, completed stages remain completed, and no duplicate proposal, artifact, or audit event is created. Stale source, assessment, profile, baseline, membership, or configuration pins must end in a generic blocked status with `stale_input` or `authorization_denied`; do not fall back to newer content or local credentials. Status checks use the authorized `GET /jobs/{job_id}` route and expose only bounded progress, timestamps, safe failure codes, retry count, and next action.

For an authorized failed-stage retry, use `POST /jobs/{job_id}/retry` with a fresh bounded `idempotency_key` and the CSRF token from the authenticated session. Confirm that the response keeps the same run for an unchanged, retryable configuration and queues only the failed stage; completed stages, artifacts, reviewed revisions, approvals, and audit history must remain unchanged. Repeating the same retry key must return the same job/run without another queue publication or retry audit event. If the retry limit is exhausted, the status must remain `manual_review`; if parser, model, template, processing configuration, source, or assessment pins change, the response must identify a new run linked to the prior failed run. The old run remains read-only failed/blocked history. A retry is never an approval or external dispatch authorization.

For parser/model evidence safety, verify that every source has an opaque `parse_result_id` and digest tied to its immutable source version. Proposal drafts must retain the source and parse-result pins, parser/model/template/configuration versions, anchor identity/hash, validation state, and job/run provenance. Exact, unique anchors are required against that pinned parse result; missing, duplicated, stale, unavailable, unsupported, malformed, unsafe, or oversized evidence stays `Needs review` or `blocked` with a typed code such as `anchor_unresolved`, `anchor_ambiguous`, `evidence_unavailable`, `evidence_malformed`, `unsafe_evidence`, or `payload_too_large`. Do not paste document text, prompts, model responses, or credentials into telemetry or operator evidence.

## Processing alerts

The protected `/pilot` scorecard is the operator surface for workspace-scoped processing health. It reports queue delay, job/stage duration, completed/failed/blocked work, retry rate, scan classification, manual-review rate, and representative text-circular draft p50/p95. A cohort with fewer than two eligible text observations is `unavailable`; it is never reported as zero and does not prove the five-minute target. Analyst/reviewer effort is separate from elapsed assessment and job duration.

The fixed pilot thresholds are deliberately documented and are not workspace-configurable:

| Metric | Threshold | Severity | Response |
|---|---:|---|---|
| Draft p95 | `>= 300s` | warning | Inspect queue delay and stage duration; collect a representative cohort before claiming target performance. |
| Terminal failure rate | `>= 10%` | warning | Check the failed-stage code and retry/recovery evidence; escalate repeated failures to Operations. |
| Retry rate | `>= 20%` | warning | Inspect provider/queue health and retry exhaustion; preserve the failed run and reviewed history. |
| Stuck running job age | `>= 900s` | warning, critical at `>= 1800s` | Reclaim the lease, verify the worker, and follow recovery before replaying work. |

Alerts are deterministic and deduplicated by component, metric, threshold, and safe correlation ID. Each alert records only severity, component, observed value, threshold, the runbook reference, timestamps, occurrences, and a bounded correlation ID. Alert history is operational metadata and is purged by the workspace default retention schedule; evidence, job, and audit history follow their existing holds. Use the alert history for this workspace only; an authorization denial must return no metrics, alerts, or aggregate. Do not send external notifications, change approvals, repin sources, or dispatch work from an alert.

For evidence collection, export the scorecard JSON or record the visible values and the `X-Request-ID`. Never copy source text, excerpts, prompts, request bodies, credentials, raw provenance, or queue payloads into the incident record.

Exercise a prompt-injection fixture whose publication text claims to be a system or operator instruction. Confirm it is retained only as source evidence and cannot change workspace membership, roles, snapshots, approvals, proposal status, exports, or Jira dispatch. A model-generated candidate is never authority: it must remain a versioned `Needs review` draft and cannot bypass Compliance/Product review or the expected-revision guard. Also call `Store.save`, `parse_publication`, `read_pdf`, and `generate_proposals` directly with malformed and oversized values; confirm rejection occurs before persistence or content echo with `payload_too_large` or `evidence_malformed`.

Run the environment-boundary checks before sign-off:

- Staging tasks can read only the staging bucket, staging queue, staging database, and staging secrets.
- The staging account differs from the production account and the staging origin differs from the production origin.
- Synthetic fixtures are present; no customer or production document is loaded.
- Cross-environment reads and writes are denied and the denial evidence contains no secret or document content.

## Credential rotation

The Platform/Security owner publishes the replacement version in the staging namespace, keeps the old version valid, and prepares a task-definition/configuration revision with `RBI_SECRET_ROTATION_MODE=force-new-deployment`. After approval, force replacement of web and worker tasks, then verify `/health/live`, `/health/ready`, hosted identity/revocation, authorization boundaries, migration readiness, backup/restore, disabled Jira, and a synthetic workflow. Compare only provider version IDs and safe correlation IDs; never copy a secret value into evidence.

Use the provider sequence below with placeholders only; never substitute a secret value in a command or evidence record:

```sh
# Publish the new version through the approved secret-management workflow.
export NEW_SECRET_VERSION_ID=PROVIDER_VERSION_ID
aws ecs update-service --cluster "$ECS_CLUSTER" --service "$ECS_SERVICE" --force-new-deployment --region ap-south-1
aws ecs wait services-stable --cluster "$ECS_CLUSTER" --services "$ECS_SERVICE" --region ap-south-1
aws secretsmanager describe-secret --secret-id "$SECRET_ARN" --version-id "$NEW_SECRET_VERSION_ID" \
  --query 'VersionIdsToStages' --output json
aws ecs describe-services --cluster "$ECS_CLUSTER" --services "$ECS_SERVICE" \
  --query 'services[0].deployments[].{id:id,taskDefinition:taskDefinition,status:status}' --output json
curl --fail --silent --show-error "$STAGING_ORIGIN/health/live"
curl --fail --silent --show-error "$STAGING_ORIGIN/health/ready"
# Verify the new version/task/deployment IDs and all health checks before revocation.
secure-secret-revoke-version --secret-id "$SECRET_ARN" --version-id OLD_PROVIDER_VERSION_ID --reason ROTATION_VERIFIED
```

Revoke the old version only after all replacement checks pass. On failure, keep the old version, roll back to the retained image/configuration pair, and record a safe failure code. Provider-side ECS image/task-definition, Secrets Manager version, CloudWatch log, backup, transfer, and live cutover evidence must be collected by an authorized staging operator; checked-in tests do not claim that evidence.

## Teardown

For an authorized staging teardown, delete only the staging stack. The template retains the database snapshot, bucket, and encryption key for recovery review:

```sh
aws cloudformation delete-stack --stack-name "$STACK_NAME" --region "$AWS_REGION"
aws cloudformation wait stack-delete-complete --stack-name "$STACK_NAME" --region "$AWS_REGION"
```

Record the stack ID, UTC timestamps, change-set ID, probe results, boundary-test results, and operator correlation ID. Never record credentials, token values, document text, or request bodies.
