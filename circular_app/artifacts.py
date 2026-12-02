"""Immutable, workspace-scoped document artifact storage boundaries."""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile


_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ArtifactError(RuntimeError):
    """An artifact operation failed without exposing document content."""

    code = "ARTIFACT_UNAVAILABLE"


class ArtifactDenied(ArtifactError):
    code = "ARTIFACT_DENIED"


class ArtifactConflict(ArtifactError):
    code = "ARTIFACT_CONFLICT"


@dataclass(frozen=True)
class ArtifactScope:
    workspace_key: str
    artifact_type: str
    source_id: int | None = None
    assessment: int | None = None
    revision: int | None = None
    entity: str | None = None


@dataclass(frozen=True)
class ArtifactRecord:
    id: int
    scope: ArtifactScope
    storage_key: str
    object_version: str | None
    digest: str
    size: int
    media_type: str
    provenance: dict


def record_from_row(row):
    try:
        provenance = json.loads(row["provenance"])
    except (KeyError, TypeError, ValueError, UnicodeError) as exc:
        raise ArtifactError("artifact metadata is invalid") from exc
    return ArtifactRecord(
        id=row["id"],
        scope=ArtifactScope(row["workspace_key"], row["artifact_type"], row["source_id"], row["assessment"], row["revision"], row["entity"]),
        storage_key=row["storage_key"],
        object_version=row["object_version"],
        digest=row["digest"],
        size=row["size"],
        media_type=row["media_type"],
        provenance=provenance,
    )


def _validate_scope(scope):
    if not isinstance(scope, ArtifactScope) or not _IDENTIFIER.fullmatch(scope.workspace_key) or not _IDENTIFIER.fullmatch(scope.artifact_type):
        raise ArtifactDenied("artifact scope is invalid")
    if scope.entity is not None and not _IDENTIFIER.fullmatch(scope.entity):
        raise ArtifactDenied("artifact scope is invalid")
    for value in (scope.source_id, scope.assessment, scope.revision):
        if value is not None and (not isinstance(value, int) or value < 1):
            raise ArtifactDenied("artifact scope is invalid")


def artifact_key(scope, digest):
    _validate_scope(scope)
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ArtifactError("artifact digest is invalid")
    parts = ["workspaces", scope.workspace_key, scope.artifact_type]
    if scope.source_id is not None:
        parts.extend(("source", str(scope.source_id)))
    if scope.assessment is not None:
        parts.extend(("assessment", str(scope.assessment)))
    if scope.revision is not None:
        parts.extend(("revision", str(scope.revision)))
    if scope.entity is not None:
        parts.extend(("entity", scope.entity))
    parts.extend(("sha256", digest))
    return "/".join(parts)


def _scope_prefix(scope):
    return artifact_key(scope, "0" * 64).rsplit("/", 2)[0] + "/"


class LocalArtifactStore:
    """Mode-0700 local object store for development and deterministic tests."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        if not self.root.is_absolute():
            raise ArtifactError("artifact root must be absolute")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root.chmod(0o700)

    def _path(self, key):
        path = PurePosixPath(key)
        if not key or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
            raise ArtifactDenied("artifact key is invalid")
        candidate = (self.root / Path(*path.parts)).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ArtifactDenied("artifact key is invalid")
        return candidate

    def put(self, key, content, media_type, metadata, context=None):
        if context is not None:
            _require_artifact_context(context, _scope_from_key(key))
        _parse_artifact_key(key)
        path = self._path(key)
        if not isinstance(content, bytes) or not media_type:
            raise ArtifactError("artifact content is invalid")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        current = self.root
        for part in path.relative_to(self.root).parts[:-1]:
            current /= part
            current.chmod(0o700)
        digest = hashlib.sha256(content).hexdigest()
        if path.exists():
            if path.is_symlink() or path.read_bytes() != content:
                raise ArtifactConflict("artifact key already contains different bytes")
            return digest
        fd, temp_name = tempfile.mkstemp(prefix=".artifact-", dir=path.parent)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            temp_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
            os.link(temp_path, path)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != content:
                raise ArtifactConflict("artifact key already contains different bytes")
            return digest
        except Exception:
            raise
        finally:
            temp_path.unlink(missing_ok=True)
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        return digest

    def get(self, key, scope, object_version=None, context=None):
        _validate_scope(scope)
        if context is not None:
            _require_artifact_context(context, scope)
        _validate_key_for_scope(key, scope)
        path = self._path(key)
        try:
            return path.read_bytes()
        except (OSError, ValueError) as exc:
            raise ArtifactError("artifact is unavailable") from exc

    def delete(self, key, scope, object_version=None, context=None):
        _validate_scope(scope)
        if context is not None:
            _require_artifact_context(context, scope)
        _validate_key_for_scope(key, scope)
        path = self._path(key)
        try:
            path.unlink(missing_ok=True)
            return True
        except OSError as exc:
            raise ArtifactError("artifact deletion is unavailable") from exc


class S3ArtifactStore:
    """Private S3-compatible store; the client is injectable for contract tests."""

    def __init__(self, bucket, kms_key_id=None, client=None):
        if not isinstance(bucket, str) or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{1,61}[a-z0-9])?", bucket):
            raise ArtifactError("artifact bucket is invalid")
        self.bucket = bucket
        if not isinstance(kms_key_id, str) or not re.fullmatch(r"arn:aws:kms:[a-z0-9-]+:[0-9]{12}:key/[A-Za-z0-9-]+", kms_key_id):
            raise ArtifactError("customer-managed KMS key is required")
        self.kms_key_id = kms_key_id
        if client is None:
            try:
                import boto3
                client = boto3.client("s3")
            except ImportError as exc:
                raise ArtifactError("object storage driver is unavailable") from exc
        self.client = client

    def put(self, key, content, media_type, metadata, context=None):
        if context is not None:
            _require_artifact_context(context, _scope_from_key(key))
        _parse_artifact_key(key)
        digest = hashlib.sha256(content).hexdigest()
        try:
            existing = self.client.head_object(Bucket=self.bucket, Key=key)
            existing_digest = existing.get("Metadata", {}).get("sha256")
            if existing_digest == digest:
                return existing.get("VersionId") or digest
            raise ArtifactConflict("artifact key already contains different bytes")
        except ArtifactConflict:
            raise
        except Exception:
            pass
        request = {
            "Bucket": self.bucket,
            "Key": key,
            "Body": content,
            "ContentType": media_type,
            "Metadata": {"sha256": digest, **{str(name): str(value) for name, value in metadata.items()}},
            "ServerSideEncryption": "aws:kms",
            "IfNoneMatch": "*",
        }
        if self.kms_key_id:
            request["SSEKMSKeyId"] = self.kms_key_id
        try:
            response = self.client.put_object(**request)
            version = response.get("VersionId")
            if not version:
                raise ArtifactError("object storage versioning is unavailable")
            return version
        except Exception as exc:
            try:
                existing = self.client.head_object(Bucket=self.bucket, Key=key)
                if existing.get("Metadata", {}).get("sha256") == digest and existing.get("VersionId"):
                    return existing["VersionId"]
            except Exception:
                pass
            if isinstance(exc, ArtifactError):
                raise
            raise ArtifactError("artifact storage is unavailable") from exc

    def get(self, key, scope, object_version=None, context=None):
        _validate_scope(scope)
        if context is not None:
            _require_artifact_context(context, scope)
        _validate_key_for_scope(key, scope)
        try:
            request = {"Bucket": self.bucket, "Key": key}
            if object_version:
                request["VersionId"] = object_version
            response = self.client.get_object(**request)
            body = response["Body"].read()
            if hashlib.sha256(body).hexdigest() != response.get("Metadata", {}).get("sha256"):
                raise ArtifactError("artifact integrity check failed")
            return body
        except ArtifactError:
            raise
        except Exception as exc:
            raise ArtifactError("artifact is unavailable") from exc

    def delete(self, key, scope, object_version=None, context=None):
        _validate_scope(scope)
        if context is not None:
            _require_artifact_context(context, scope)
        _validate_key_for_scope(key, scope)
        if not object_version:
            raise ArtifactError("versioned artifact deletion requires an object version")
        request = {"Bucket": self.bucket, "Key": key}
        if object_version:
            request["VersionId"] = object_version
        try:
            self.client.delete_object(**request)
            return True
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code")
            if code in {"NoSuchVersion", "NoSuchKey", "404", "NotFound"}:
                return True
            raise ArtifactError("artifact deletion is unavailable") from exc


def _scope_from_key(key):
    return _parse_artifact_key(key)[0]


def _parse_artifact_key(key):
    """Parse and validate the complete canonical key, including its digest."""
    if not isinstance(key, str) or key != "/".join(key.split("/")):
        raise ArtifactDenied("artifact key is invalid")
    parts = key.split("/")
    if len(parts) < 5 or parts[:1] != ["workspaces"]:
        raise ArtifactDenied("artifact key is invalid")
    workspace_key, artifact_type = parts[1:3]
    values = {"source": None, "assessment": None, "revision": None, "entity": None}
    index = 3
    last = None
    while index < len(parts) - 2:
        name, value = parts[index:index + 2]
        if name not in values or values[name] is not None or (last is not None and list(values).index(name) <= last):
            raise ArtifactDenied("artifact key is invalid")
        if name == "entity":
            if not _IDENTIFIER.fullmatch(value):
                raise ArtifactDenied("artifact key is invalid")
            values[name] = value
        elif not re.fullmatch(r"[1-9][0-9]*", value):
            raise ArtifactDenied("artifact key is invalid")
        else:
            values[name] = int(value)
        last = list(values).index(name)
        index += 2
    if parts[index:index + 2][:1] != ["sha256"] or index + 2 != len(parts) or not re.fullmatch(r"[0-9a-f]{64}", parts[index + 1]):
        raise ArtifactDenied("artifact key is invalid")
    scope = ArtifactScope(workspace_key, artifact_type, source_id=values["source"],
                          assessment=values["assessment"], revision=values["revision"],
                          entity=values["entity"])
    _validate_scope(scope)
    digest = parts[index + 1]
    if artifact_key(scope, digest) != key:
        raise ArtifactDenied("artifact key is invalid")
    return scope, digest


def _validate_key_for_scope(key, scope):
    parsed_scope, _ = _parse_artifact_key(key)
    if parsed_scope != scope:
        raise ArtifactDenied("artifact scope does not match")


def _require_artifact_context(context, scope):
    if (context.workspace_key != scope.workspace_key
            or context.entity is not None and context.entity != scope.entity
            or context.revision is not None and context.revision != scope.revision
            or not context.permits(scope.entity)):
        raise ArtifactDenied("artifact scope does not match")


def read_artifact(object_store, record, scope, context=None):
    """Read only the exact workspace/entity/revision-pinned artifact."""
    _validate_scope(scope)
    if context is not None:
        _require_artifact_context(context, scope)
    if not isinstance(record, ArtifactRecord) or record.scope != scope:
        raise ArtifactDenied("artifact scope does not match")
    content = object_store.get(record.storage_key, scope, record.object_version, context=context)
    if len(content) != record.size or hashlib.sha256(content).hexdigest() != record.digest:
        raise ArtifactError("artifact integrity check failed")
    return content


def record_artifact(db, object_store, scope, content, media_type, provenance, created_at=None, context=None):
    """Persist immutable bytes first, then its scope-bound relational metadata."""
    _validate_scope(scope)
    if context is not None:
        _require_artifact_context(context, scope)
    if object_store is None or not isinstance(provenance, dict) or not isinstance(content, bytes) or not media_type:
        raise ArtifactError("artifact metadata is invalid")
    digest = hashlib.sha256(content).hexdigest()
    key = artifact_key(scope, digest)
    object_version = object_store.put(key, content, media_type, {
        "workspace-key": scope.workspace_key,
        "artifact-type": scope.artifact_type,
    }, context=context)
    columns = "workspace_key, artifact_type, storage_key, object_version, digest, size, media_type, provenance, source_id, assessment, revision, entity"
    values = (scope.workspace_key, scope.artifact_type, key, object_version, digest, len(content), media_type,
              json.dumps(provenance, ensure_ascii=False, sort_keys=True), scope.source_id, scope.assessment, scope.revision, scope.entity)
    if created_at is not None:
        columns += ", created_at"
        values += (created_at,)
    cursor = db.execute(
        f"INSERT OR IGNORE INTO artifact ({columns}) VALUES ({', '.join('?' for _ in values)})",
        values,
    )
    if cursor.rowcount == 0:
        row = db.execute("SELECT id, digest FROM artifact WHERE storage_key = ?", (key,)).fetchone()
        if not row or row["digest"] != digest:
            raise ArtifactConflict("artifact metadata conflicts with existing data")
    if getattr(db, "dialect", "sqlite") == "postgres":
        row = db.execute("SELECT * FROM artifact WHERE storage_key = ?", (key,)).fetchone()
    else:
        row = db.execute("SELECT * FROM artifact WHERE storage_key = ?", (key,)).fetchone()
    return row
