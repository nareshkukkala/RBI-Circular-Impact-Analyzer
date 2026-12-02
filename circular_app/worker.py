"""Durable processing worker entrypoint.

The worker accepts only queue envelopes containing job and stage identifiers;
all protected inputs and authorization facts are loaded from the database.
"""

import argparse
import json
import os
from pathlib import Path

from .artifacts import LocalArtifactStore, S3ArtifactStore
from .database import PostgresStore
from .jobs import DurableJobService, JobError
from .sources import Store


def _store(path=None):
    database_url = os.environ.get("RBI_DATABASE_URL", "").strip()
    if database_url:
        bucket = os.environ.get("RBI_ARTIFACT_BUCKET")
        artifact_store = S3ArtifactStore(bucket, os.environ.get("RBI_ARTIFACT_KMS_KEY_ID")) if bucket else None
        return PostgresStore(database_url, artifact_store=artifact_store)
    path = path or os.environ.get("RBI_DATABASE_PATH") or str(Path(os.environ.get("RBI_DATA_DIR", "/tmp")) / "workspace.sqlite3")
    return Store(Path(path))


def process_message(store, message, owner="worker"):
    if isinstance(message, str):
        message = json.loads(message)
    return DurableJobService(store).execute(message, owner=owner)


def poll_once(store, queue_url=None, owner="worker", client=None):
    queue_url = queue_url or os.environ.get("RBI_STAGING_QUEUE_URL") or os.environ.get("RBI_PROCESSING_QUEUE_URL")
    if not queue_url:
        raise JobError("The processing queue is not configured.", "queue_unavailable")
    if client is None:
        try:
            import boto3
            client = boto3.client("sqs")
        except Exception as exc:
            raise JobError("The processing queue is unavailable.", "queue_unavailable", True) from exc
    response = client.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=1, WaitTimeSeconds=10, VisibilityTimeout=360)
    messages = response.get("Messages", [])
    if not messages:
        return None
    message = messages[0]
    try:
        envelope = json.loads(message["Body"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        client.delete_message(QueueUrl=queue_url, ReceiptHandle=message["ReceiptHandle"])
        return {"completed": False, "terminal": True, "failure_code": "invalid_message"}
    try:
        result = process_message(store, envelope, owner=owner)
    except JobError as exc:
        if exc.code in {"invalid_message", "authorization_denied"}:
            client.delete_message(QueueUrl=queue_url, ReceiptHandle=message["ReceiptHandle"])
            return {"completed": False, "terminal": True, "failure_code": exc.code}
        raise
    except Exception:
        # Leave the message for the queue's bounded redelivery/DLQ policy.
        raise
    if result and result.get("terminal"):
        client.delete_message(QueueUrl=queue_url, ReceiptHandle=message["ReceiptHandle"])
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run one durable processing stage from the protected queue.")
    parser.add_argument("--sqlite", type=Path, help="Local workspace database for offline worker runs.")
    parser.add_argument("--message", help="One identifier-only queue message as JSON.")
    parser.add_argument("--owner", default=os.environ.get("RBI_WORKER_ID", "worker"))
    parser.add_argument("--recover", action="store_true", help="Requeue expired stage leases before processing.")
    args = parser.parse_args(argv)
    store = _store(args.sqlite)
    service = DurableJobService(store)
    try:
        if args.recover:
            service.recover_expired(republish=True)
        result = process_message(store, args.message, args.owner) if args.message else poll_once(store, owner=args.owner)
    except (JobError, ValueError, KeyError) as exc:
        print(json.dumps({"status": "failed", "failure_code": getattr(exc, "code", "invalid_message")}))
        return 2
    if result is not None:
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
