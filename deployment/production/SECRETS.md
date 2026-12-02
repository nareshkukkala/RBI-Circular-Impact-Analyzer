# Production secret bindings

This repository contains an offline staging contract, not a production CloudFormation template. Production bindings are provider-owned evidence and require an authorized operator to verify them in the production account; local tests never claim that evidence.

The production task/configuration contract must bind these names to production-only secret versions and the `production` namespace:

| Consumer | Injected name | Required evidence |
|---|---|---|
| Database | `RBI_DATABASE_URL` | PostgreSQL URL resolves from the production database secret; no SQLite fallback. |
| Hosted accounts/OIDC | `RBI_STAGING_ACCOUNTS_JSON` / `RBI_STAGING_OIDC_SECRET_ARN` equivalent production bindings | Provider task definition points only to production account and Cognito resources. |
| Jira | `RBI_JIRA_CREDENTIALS_JSON` plus `RBI_JIRA_CREDENTIAL_VERSION` | Jira secret version ID, target, and task deployment are production-scoped; the token value is never recorded. |
| Backup HMAC | `RBI_BACKUP_HMAC_KEY` | Backup operator runtime receives only the production HMAC version; bundle and audit evidence contain no key. |
| Artifact storage | `RBI_ARTIFACT_BUCKET` plus `RBI_ARTIFACT_KMS_KEY_ID` | Production bucket/KMS policy is least-privilege and separate from staging. |

For rotation, publish the new production version while the old version remains valid, update the provider binding, force a new ECS deployment, verify the new secret version ID and replacement task/deployment health, then revoke the old version. Record only provider IDs, safe health outcomes, timestamps, and correlation IDs. A failed verification keeps the old version active and rolls back the task/configuration pair.

The staging template deliberately has no Jira or production-secret binding. Production account, image, task, secret-version, log, backup, transfer, and live cutover evidence remains an operator-required release-gate item.
