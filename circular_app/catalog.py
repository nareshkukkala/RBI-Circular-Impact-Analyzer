"""Immutable workspace profiles and product baselines."""
from contextlib import closing
from hashlib import sha256
import json
import re

from .pdf import format_pdf_pages, pdf_page_sections, read_pdf
from .sources import IntakeError, MAX_BYTES
from .authorization import require_context


KINDS = {
    "profile": {"analyst", "admin"},
    "baseline": {"analyst", "admin", "product"},
}
PROFILE_FIELDS = (
    "entity", "product", "owner", "classification", "business_model", "role", "partner", "profile",
)
BASELINE_IDENTITY = ("name", "product", "owner")
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+([^\n]+)$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)")
MAX_MARKDOWN_BYTES = 256 * 1024


def checked_fields(fields, keys, required):
    result = {}
    for name in keys:
        value = fields.get(name, "")
        if not isinstance(value, str):
            raise IntakeError(f"Enter text for {name.replace('_', ' ')}.")
        value = value.strip()
        if name in required and not value:
            raise IntakeError(f"Enter {name.replace('_', ' ')}.")
        if len(value) > (20000 if name == "profile" else 300):
            raise IntakeError(f"{name.replace('_', ' ').capitalize()} is too long.")
        result[name] = value
    return result


def markdown_sections(document):
    sections = []
    open_fence = None
    for number, line in enumerate(document.splitlines(), 1):
        fence = FENCE.match(line)
        if fence:
            marker, rest = fence.groups()
            if open_fence is None:
                open_fence = marker
            elif marker[0] == open_fence[0] and len(marker) >= len(open_fence) and not rest.strip():
                open_fence = None
        elif open_fence is None and (heading := HEADING.fullmatch(line)):
            label = re.sub(r"[ \t]+#+$", "", heading[2].strip()).strip()
            if label:
                sections.append({"label": label, "line": number, "level": len(heading[1])})
    return sections


def baseline_data(fields):
    data = checked_fields(fields, BASELINE_IDENTITY, BASELINE_IDENTITY)
    document_format = fields.get("format", "markdown")
    document = fields.get("document")
    features = fields.get("features", "")
    if not isinstance(features, str) or len(features) > 20000:
        raise IntakeError("Enter a feature inventory up to 20,000 characters.")
    features = list(dict.fromkeys(line.strip() for line in features.splitlines() if line.strip()))
    if document_format == "manual":
        if not features:
            raise IntakeError("Enter at least one feature or process for a manual baseline.")
        text = "\n".join(features)
        original = text.encode("utf-8")
        sections = []
        status = "Manual inventory"
    elif document_format == "markdown":
        if not isinstance(document, str):
            raise IntakeError("Provide the Markdown baseline as text.")
        original = document.encode("utf-8")
        if len(original) > MAX_MARKDOWN_BYTES:
            raise IntakeError("The Markdown baseline must be at most 256 KiB.")
        text = document
        sections = markdown_sections(document)
        status = "Text available"
    elif document_format == "pdf":
        if not isinstance(document, bytes) or not document.startswith(b"%PDF-"):
            raise IntakeError("Choose a PDF baseline.")
        if len(document) > MAX_BYTES:
            raise IntakeError("The PDF baseline must be at most 8 MiB.")
        original = document
        try:
            text, status = format_pdf_pages(read_pdf(document))
        except ValueError as exc:
            raise IntakeError(str(exc)) from exc
        sections = [{"label": f"Page {page}", "page": page, "status": label}
                    for page, label, _ in pdf_page_sections(text)]
    else:
        raise IntakeError("Choose Markdown, PDF, or manual inventory for the product baseline.")
    if not text.strip():
        raise IntakeError("The product baseline needs readable text.")
    data.update(
        text=text,
        sections=sections,
        features=features,
        format=document_format,
        digest=sha256(original).hexdigest(),
        parse_status=status,
    )
    return data, original


def decode(row):
    return {
        "id": row["id"], "version": row["version"], "kind": row["kind"],
        "actor": row["actor"], "created": row["created"], "data": json.loads(row["payload"]),
    }


class Catalog:
    def __init__(self, store):
        self.store = store

    def save(self, kind, fields, actor, record_id=None, expected=None, identity=None, context=None):
        if kind not in KINDS:
            raise IntakeError("Choose a profile or baseline.")
        if actor not in KINDS[kind]:
            raise IntakeError("This action requires a different workspace role.")
        if kind == "profile":
            data = checked_fields(fields, PROFILE_FIELDS, PROFILE_FIELDS[:4])
            original = None
        else:
            data, original = baseline_data(fields)
        require_context(context, self.store, entity=data.get("entity"), roles={actor})
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if record_id is None:
                record_id = db.execute(
                    "SELECT COALESCE(MAX(id),0)+1 FROM catalog_revision WHERE kind = ?", (kind,),
                ).fetchone()[0]
                version = 1
            else:
                latest = db.execute(
                    "SELECT MAX(version) FROM catalog_revision WHERE workspace_key = ? AND kind = ? AND id = ?",
                    (self.store.workspace_key, kind, record_id),
                ).fetchone()[0]
                if latest is None:
                    raise IntakeError("Choose a saved catalog record.")
                if latest != expected:
                    raise IntakeError("This catalog record changed. Reload the current version.")
                version = latest + 1
            db.execute(
                "INSERT INTO catalog_revision (workspace_key,kind,id,version,payload,original,actor) VALUES (?,?,?,?,?,?,?)",
                (self.store.workspace_key, kind, record_id, version, json.dumps(data, ensure_ascii=False), original, identity or actor),
            )
            row = db.execute(
                "SELECT kind,id,version,payload,actor,created FROM catalog_revision "
                "WHERE workspace_key=? AND kind=? AND id=? AND version=?", (self.store.workspace_key, kind, record_id, version),
            ).fetchone()
        return decode(row)

    def list(self, kind, context=None):
        current = require_context(context, self.store)
        with closing(self.store.connect()) as db:
            rows = [decode(row) for row in db.execute("""
                SELECT kind,id,version,payload,actor,created FROM catalog_revision AS latest
                WHERE workspace_key=? AND kind=? AND (CAST(? AS INTEGER) IS NULL OR version=?) AND version=(
                    SELECT MAX(version) FROM catalog_revision
                    WHERE workspace_key=latest.workspace_key AND kind=latest.kind AND id=latest.id
                ) ORDER BY id
            """, (self.store.workspace_key, kind, current.revision, current.revision))]
        visible = []
        for row in rows:
            row_context = require_context(current, self.store, revision=row["version"])
            if row_context.permits(row["data"].get("entity")):
                visible.append(row)
        return visible

    def get(self, kind, record_id, version=None, context=None):
        current = require_context(context, self.store, revision=version)
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT kind,id,version,payload,actor,created FROM catalog_revision "
                "WHERE workspace_key=? AND kind=? AND id=? AND (CAST(? AS INTEGER) IS NULL OR version=?) ORDER BY version DESC LIMIT 1",
                (self.store.workspace_key, kind, record_id, version, version),
            ).fetchone()
        result = decode(row) if row else None
        if result:
            require_context(current, self.store, entity=result["data"].get("entity"), revision=result["version"])
        return result

    def history(self, kind, record_id, context=None, revision=None):
        current = require_context(context, self.store, revision=revision)
        with closing(self.store.connect()) as db:
            rows = [decode(row) for row in db.execute(
                "SELECT kind,id,version,payload,actor,created FROM catalog_revision "
                "WHERE workspace_key=? AND kind=? AND id=? AND (CAST(? AS INTEGER) IS NULL OR version=?) ORDER BY version DESC",
                (self.store.workspace_key, kind, record_id, revision if revision is not None else current.revision,
                 revision if revision is not None else current.revision),
            )]
        visible = []
        for row in rows:
            row_context = require_context(current, self.store, revision=row["version"])
            if row_context.permits(row["data"].get("entity")):
                visible.append(row)
        return visible

    def original(self, kind, record_id, version, context=None):
        current = require_context(context, self.store, revision=version)
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT * FROM catalog_revision WHERE workspace_key=? AND kind=? AND id=? AND version=?",
                (self.store.workspace_key, kind, record_id, version),
            ).fetchone()
        if row:
            require_context(current, self.store, entity=json.loads(row["payload"]).get("entity"), revision=row["version"])
        return row["original"] if row else None
