"""Focused queue polling behavior tests."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from circular_app.jobs import JobError
from circular_app.sources import Store
from circular_app.worker import poll_once


class FakeSQS:
    def __init__(self, body):
        self.body = body
        self.received = []
        self.deleted = []

    def receive_message(self, **kwargs):
        self.received.append(kwargs)
        return {"Messages": [{"Body": self.body, "ReceiptHandle": "receipt-1"}]}

    def delete_message(self, **kwargs):
        self.deleted.append(kwargs)


class WorkerTests(unittest.TestCase):
    def test_malformed_message_is_deleted_as_terminal(self):
        with TemporaryDirectory() as temp:
            client = FakeSQS("not-json")
            result = poll_once(Store(Path(temp) / "workspace.sqlite3"), queue_url="queue-1", client=client)
            self.assertEqual(result["failure_code"], "invalid_message")
            self.assertEqual(client.deleted[0]["QueueUrl"], "queue-1")

    def test_terminal_result_is_deleted_but_retryable_result_is_retained(self):
        with TemporaryDirectory() as temp:
            store = Store(Path(temp) / "workspace.sqlite3")
            envelope = {"job_id": "job_" + "a" * 32}
            terminal_client = FakeSQS(json.dumps(envelope))
            with patch("circular_app.worker.process_message", return_value={"terminal": True}):
                poll_once(store, queue_url="queue-2", client=terminal_client)
            self.assertEqual(len(terminal_client.deleted), 1)
            retry_client = FakeSQS(json.dumps(envelope))
            with patch("circular_app.worker.process_message", return_value={"terminal": False}):
                poll_once(store, queue_url="queue-2", client=retry_client)
            self.assertEqual(retry_client.deleted, [])
            self.assertEqual(terminal_client.received[0]["QueueUrl"], "queue-2")

    def test_missing_queue_configuration_fails_closed(self):
        with TemporaryDirectory() as temp:
            with self.assertRaises(JobError) as error:
                poll_once(Store(Path(temp) / "workspace.sqlite3"), queue_url="")
            self.assertEqual(error.exception.code, "queue_unavailable")


if __name__ == "__main__":
    unittest.main()
