"""Protected artifact storage and scope-boundary tests."""

from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import unittest

from circular_app.artifacts import (
    ArtifactConflict,
    ArtifactDenied,
    ArtifactScope,
    LocalArtifactStore,
    S3ArtifactStore,
)
from circular_app.sources import Store


class ArtifactTests(unittest.TestCase):
    def test_local_store_is_immutable_private_and_scope_bound(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "objects"
            store = LocalArtifactStore(root)
            scope = ArtifactScope("workspace-a", "source-original", source_id=1)
            key = "workspaces/workspace-a/source-original/source/1/sha256/" + "a" * 64
            content = b"protected evidence"
            self.assertEqual(store.put(key, content, "application/pdf", {}), __import__("hashlib").sha256(content).hexdigest())
            self.assertEqual(store.get(key, scope), content)
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)
            self.assertTrue(all(path.stat().st_mode & 0o777 == (0o700 if path.is_dir() else 0o600) for path in root.rglob("*")))
            with self.assertRaises(ArtifactConflict):
                store.put(key, b"different", "application/pdf", {})
            with self.assertRaises(ArtifactDenied):
                store.get(key, ArtifactScope("workspace-b", "source-original", source_id=1))
            with self.assertRaises(ArtifactDenied):
                store.get(key, ArtifactScope("workspace-a", "source-original", source_id=2))
            with self.assertRaises(ArtifactDenied):
                store.put("../escape", content, "text/plain", {})
            pinned = ArtifactScope("workspace-a", "assessment-evidence", source_id=1, assessment=7, revision=3, entity="bank-a")
            pinned_key = "workspaces/workspace-a/assessment-evidence/source/1/assessment/7/revision/3/entity/bank-a/sha256/" + "b" * 64
            store.put(pinned_key, content, "application/pdf", {})
            with self.assertRaises(ArtifactDenied):
                store.get(pinned_key, ArtifactScope("workspace-a", "assessment-evidence", source_id=1, assessment=7, revision=3, entity="bank-b"))

    def test_source_save_records_original_artifact_metadata(self):
        with TemporaryDirectory() as temp:
            source = Store(Path(temp) / "workspace.sqlite3")
            source_id, _ = source.save(
                "https://rbi.org.in/a", "https://rbi.org.in/a", "RBI", "text/html",
                b"<html><body>Protected source evidence words for artifact metadata.</body></html>",
            )
            with source.connect() as db:
                row = db.execute("SELECT * FROM artifact WHERE source_id = ?", (source_id,)).fetchone()
            self.assertEqual(row["workspace_key"], source.workspace_key)
            self.assertEqual(row["artifact_type"], "source-original")
            self.assertEqual(row["media_type"], "text/html")
            self.assertEqual(source.artifact_store.get(row["storage_key"], ArtifactScope(source.workspace_key, "source-original", source_id=source_id)), b"<html><body>Protected source evidence words for artifact metadata.</body></html>")

    def test_s3_adapter_sets_private_encryption_and_integrity_metadata(self):
        class Body:
            def read(self):
                return b"object bytes"

        class Client:
            def __init__(self):
                self.put = None
                self.get = None

            def head_object(self, **kwargs):
                raise RuntimeError("not found")

            def put_object(self, **kwargs):
                self.put = kwargs
                return {"VersionId": "version-1"}

            def get_object(self, **kwargs):
                self.get = kwargs
                return {"Body": Body(), "Metadata": {"sha256": hashlib.sha256(b"object bytes").hexdigest()}}

            def delete_object(self, **kwargs):
                error = RuntimeError("already deleted")
                error.response = {"Error": {"Code": "NoSuchVersion"}}
                raise error

        client = Client()
        kms_arn = "arn:aws:kms:ap-south-1:111122223333:key/test"
        store = S3ArtifactStore("rbi-artifacts", kms_arn, client=client)
        scope = ArtifactScope("workspace-a", "source-original", source_id=1)
        key = "workspaces/workspace-a/source-original/source/1/sha256/" + "a" * 64
        version = store.put(key, b"object bytes", "application/pdf", {"workspace-key": "workspace-a"})
        self.assertEqual(version, "version-1")
        self.assertEqual(client.put["ServerSideEncryption"], "aws:kms")
        self.assertEqual(client.put["SSEKMSKeyId"], kms_arn)
        self.assertEqual(client.put["Metadata"]["workspace-key"], "workspace-a")
        self.assertEqual(store.get(key, scope, version), b"object bytes")
        self.assertEqual(client.get["VersionId"], version)
        with self.assertRaises(ArtifactDenied):
            store.get(key, ArtifactScope("workspace-b", "source-original", source_id=1), version)
        self.assertTrue(store.delete(key, scope, version))


if __name__ == "__main__":
    unittest.main()
