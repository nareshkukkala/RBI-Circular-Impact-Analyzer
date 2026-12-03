# Staging rollback runbook

Rollback restores the last known-good application/configuration pair. It is an operator-controlled recovery action for the separate staging account in `ap-south-1`; CI never executes AWS changes.

## Trigger and evidence

Before any provider action, record the Story 6.4 rollback or withdraw transition through the protected release checklist. The authenticated Operations actor must record the reason, exact pilot scope, environment, correlation ID, confirmation that external writes are stopped by the operator, and bounded recovery/rollback evidence. This ledger action is immutable and record-only; it does not execute AWS changes or delete data. Keep production access blocked until the release authority completes the separate rollback procedure and records its provider evidence.

Start rollback when a release fails `/health/live`, `/health/ready`, authorization, audit visibility, or a representative synthetic workflow. Record the safe release commit, current and previous ECR digests, CloudFormation stack ID, UTC timestamps, probe results, and a correlation ID. Do not record passwords, tokens, secret values, document text, or request bodies.

Before preparing the change set, retrieve the previous pair from the release evidence store:

- the full 40-character release commit;
- an immutable ECR image URI ending in `@sha256:<64 hex characters>`;
- the exact non-secret parameter document used by the previous release;
- the SHA-256 digest of that parameter document;
- the retained resources `StagingBucket`, `StagingDatabase`, and `StagingKey`.

Validate the pair without contacting AWS or exposing values:

```sh
python scripts/verify_release.py --rollback-pair /secure/operator/recovery/previous-pair.json
```

The pair file must set `execute` to `false`. Its configuration parameter file must remain outside the repository and must not contain passwords, tokens, or secret values. The validator rejects a changed parameter digest, mutable image tag, production region, missing retained resource, or in-repository parameter file.

## Prepare, review, and execute

Use the previous image digest and exact approved non-secret parameters to prepare a CloudFormation change set. Keep the command in preview mode until the release owner approves it:

```sh
export AWS_REGION=ap-south-1
export STACK_NAME=rbi-analyzer-staging
export TEMPLATE=deployment/staging/template.json
export PARAMETERS=/secure/operator/recovery/previous-parameters.json
mapfile -t ROLLBACK_OVERRIDES < <(jq -r 'to_entries[] | "\(.key)=\(.value)"' "$PARAMETERS")
aws cloudformation deploy \
  --stack-name "$STACK_NAME" \
  --template-file "$TEMPLATE" \
  --region "$AWS_REGION" \
  --capabilities CAPABILITY_IAM \
  --no-execute-changeset \
  --parameter-overrides "${ROLLBACK_OVERRIDES[@]}"
```

The parameter document is a JSON object containing only non-secret `ParameterKey: ParameterValue` pairs; keep it outside the repository. Secret rotation is independent: never put a secret value or secret payload in this file. If a new version was applied, restore the previous task/configuration reference while the old version remains valid; revoke it only after the replacement is verified or the rollback is complete.

Review the change set and confirm that only application/configuration resources change. It must not delete or replace the bucket, database, encryption key, queue, or retained log evidence. Confirm the previous digest, stack, staging account, region, and parameter-document digest. A release owner must approve the change set before execution:

```sh
export CHANGE_SET_NAME=CHANGE_SET_NAME
aws cloudformation describe-change-set \
  --stack-name "$STACK_NAME" \
  --change-set-name "$CHANGE_SET_NAME" \
  --region "$AWS_REGION" \
  --query 'Changes[].ResourceChange.{LogicalResourceId:LogicalResourceId,Action:Action,Replacement:Replacement}' \
  --output json > /tmp/rbi-staging-rollback-changes.json
jq -e 'all(.[]; ((.LogicalResourceId | IN("StagingBucket", "StagingDatabase", "StagingKey")) | not) or ((.Action != "Delete") and (.Replacement != "True")))' \
  /tmp/rbi-staging-rollback-changes.json
aws cloudformation execute-change-set \
  --stack-name "$STACK_NAME" \
  --change-set-name "$CHANGE_SET_NAME" \
  --region "$AWS_REGION"
aws cloudformation wait stack-update-complete \
  --stack-name "$STACK_NAME" \
  --region "$AWS_REGION"
```

## Verify recovery

Run the probes first, then the same synthetic checks that failed the release:

```sh
# Re-run the Story 1.3 offline preflight with the approved staging origin and account values.
python -m deployment.staging.validate
curl --fail --silent --show-error "$STAGING_ORIGIN/health/live"
curl --fail --silent --show-error "$STAGING_ORIGIN/health/ready"
# Use credentials supplied by the operator's secure shell, never literal values in this runbook.
curl --fail --silent --show-error --user "$ANALYST_AUTH" "$STAGING_ORIGIN/assessments"
curl --fail --silent --show-error --user "$AUDIT_AUTH" "$STAGING_ORIGIN/assessments/$ASSESSMENT_ID?revision=$APPROVED_REVISION"
# Re-run the checked-in synthetic workflow and probe contracts as a local evidence supplement.
python -m unittest tests.test_workflow tests.test_runtime
```

The local checks supplement the live staging requests; record the live response status, safe correlation ID, authorization result, audit result, and representative-flow result separately.

Verify all of the following before promotion resumes:

1. The previous immutable image digest is running and the new task definition is stable.
2. HTTPS redirect and TLS behavior remain intact; no development server is publicly reachable.
3. Analyst/compliance/product/operations/audit authorization checks still enforce their existing boundaries.
4. Audit accounts can see approved revisions within the configured retention window and cannot mutate them.
5. A synthetic source-to-assessment-to-approved-report flow completes without cross-workspace access.
6. No workspace data, source revision, approval, audit record, object, database, key, queue message, or external write was deleted or duplicated.
7. Logs contain only safe stage/outcome/correlation fields.
8. The release ledger contains the rollback/withdrawal actor, reason, correlation, external-write-stop record, and recovery evidence, with no provider payload or document content.

Record the verification evidence and correlation ID. If any check fails, stop promotion, keep the recovered release isolated, and open an incident for the Release, Runtime, Data, Security, and Operations owners.
