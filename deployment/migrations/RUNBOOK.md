# Transactional schema migration runbook

This runbook applies the versioned schema before the application is enabled. It covers the local SQLite development database and the managed PostgreSQL 16 staging target. It never drops, truncates, rewrites, or re-associates workspace records.

## Preconditions

1. Record the release commit, schema version, environment, UTC start time, operator, and safe correlation ID.
2. Confirm the target is the staging or approved pilot environment; never point the command at production credentials during local validation.
3. Confirm a tested backup or source snapshot exists before upgrading an existing database.
4. Confirm the migration package version is the one shipped with the immutable application artifact.

## Apply and validate

For a local SQLite file:

```sh
python -m circular_app.migrations --sqlite /srv/rbi-circular-impact-analyzer/workspace.sqlite3
python -m circular_app.migrations --sqlite /srv/rbi-circular-impact-analyzer/workspace.sqlite3 --validate-only
```

For managed PostgreSQL, inject the URL from the environment's database secret; do not put it in a command, parameter file, or log. The runtime contract must identify the same environment and use provider-native replacement on rotation:

```sh
export RBI_ENVIRONMENT=staging
export RBI_SECRET_NAMESPACE=staging
export RBI_SECRET_CONTRACT_VERSION=1
export RBI_SECRET_ROTATION_MODE=force-new-deployment
export RBI_DATABASE_URL="$(secure-secret-read-url)"
python -m circular_app.migrations
unset RBI_DATABASE_URL
```

The command prints only `MIGRATIONS_OK` or a safe failure code. Readiness must remain unavailable until the schema-history version equals the application version and every required owner table exists.

## SQLite-to-PostgreSQL transfer

Export only from a mode-0600 SQLite source, and store the snapshot outside the repository with mode 0600:

```sh
python -m circular_app.migrations \
  --sqlite /secure/source/workspace.sqlite3 \
  --export-snapshot /secure/transfer/workspace.json
```

The snapshot contains versioned table rows and base64-encoded binary fields. Import it into an already-migrated PostgreSQL target through the operator CLI:

```sh
export RBI_ENVIRONMENT=staging
export RBI_SECRET_NAMESPACE=staging
export RBI_SECRET_CONTRACT_VERSION=1
export RBI_SECRET_ROTATION_MODE=force-new-deployment
export RBI_DATABASE_URL="$(secure-secret-read-url)"
python -m circular_app.migrations --import-snapshot /secure/transfer/workspace.json
unset RBI_DATABASE_URL
```

The import is transactional and idempotent only for byte-identical rows; conflicting target data fails closed. Verify row counts, source digests, revision IDs, approvals, exports, and audit visibility before enabling traffic.

## Workspace backup and restore drill

Create a private local/CI backup bundle only from a ready mode-0600 SQLite workspace. The bundle contains `workspace.json` plus a mode-0600 integrity manifest; it includes protected object bytes, metadata, workflow history, retention events, and recovery-drill history without logging document text:

```sh
python3 -m circular_app.backup create \
  --sqlite /secure/source/workspace.sqlite3 \
  --output /secure/backups/workspace-2026-12-01 \
  --hmac-key-env RBI_BACKUP_HMAC_KEY
```

Restore only into a new target path. The command verifies workspace ownership, table counts, source versions/digests, assessment pins and approval/export/integration summaries, artifact bytes, and audit/retention history before recording a successful drill with RPO/RTO and operator action:

```sh
python3 -m circular_app.backup restore \
  --backup /secure/backups/workspace-2026-12-01 \
  --sqlite /secure/restore/workspace.sqlite3 \
  --operator-action quarterly_restore_drill \
  --hmac-key-env RBI_BACKUP_HMAC_KEY
```

Modified manifests, missing objects, identity mismatches, unsafe permissions, and non-empty targets fail closed. Inject the HMAC key from the environment's managed secret contract; it is never read from an operator file or written into the bundle. HMAC authenticates the manifest; store local bundles only on an encrypted volume. Managed PostgreSQL snapshots, object-store backup/version retention, KMS backup policy, backup encryption, and live staging recovery remain separate owner-approved provider evidence; local bundle tests do not claim that evidence.

## Secret rotation and evidence

The Security/Platform owner publishes a new version in the environment-specific secret namespace and keeps the old version temporarily valid. Update the approved task/configuration reference, set the provider's force-new-deployment behavior, and verify health, schema readiness, authorization, backup/restore, and representative synthetic operations on replacement tasks. Record only the secret name, provider version IDs, task-definition revision, safe outcome, UTC time, and correlation ID. Never record values or provider payloads.

Revoke the old version only after replacement verification succeeds. If replacement fails, keep the old version active, roll back the task/configuration pair, and emit a safe failure code. An already-revoked value must fail closed; it must not trigger a fallback to SQLite, local storage, fixture credentials, or another environment. Provider-side task-definition, image, secret-version, log, backup, transfer, and live-rotation evidence requires an authorized staging operator and is not claimed by local tests.

## Failure and rollback

If a migration fails, keep the application disabled, preserve the original database, record only the safe failure code and correlation ID, and restore or retry from the last verified backup. Never repair a failed migration by dropping tables or editing schema-history rows. A schema mismatch blocks readiness and the release gate until the migration is corrected and re-run successfully.
