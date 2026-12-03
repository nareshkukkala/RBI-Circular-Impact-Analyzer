"""Publisher intake and immutable version storage for the local workspace."""
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPSConnection
from ipaddress import ip_address
import json
import re
from queue import Empty, SimpleQueue
import socket
import sqlite3
from pathlib import Path
from time import monotonic
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .artifacts import ArtifactScope, LocalArtifactStore, record_artifact
from .authorization import require_context
from .migrations import apply_migrations, schema_ready

HOSTS = {
    "rbi.org.in": "RBI",
    "www.rbi.org.in": "RBI",
    "npci.org.in": "NPCI",
    "www.npci.org.in": "NPCI",
}
MAX_BYTES = 8 * 1024 * 1024
PARSER_VERSION = "parser-v1"
CONFIGURATION_VERSION = "processing-v1"
PARSE_RESULT_ID = re.compile(r"parse_[a-f0-9]{32}\Z")
BOILERPLATE_TAGS = {"aside", "footer", "header", "nav", "script", "style", "template"}
HTML_VOID_ELEMENTS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
    "source", "track", "wbr",
})
BOILERPLATE_MARKERS = re.compile(
    r"(?:^|[-_ ])(?:breadcrumb|cookie|footer|header|menu|nav|navigation)(?:$|[-_ ])",
    re.IGNORECASE,
)
MIN_SUBSTANTIVE_WORDS = 20


class IntakeError(ValueError):
    """A publication could not be safely registered."""

    def __init__(self, message="The publication could not be safely registered.", code="evidence_invalid"):
        self.code = code
        super().__init__(message)


class PublisherRefused(IntakeError):
    """The publisher returned an HTTP 403 response."""


def publisher(url):
    if len(url) > 2048 or re.search(r"[\x00-\x20\x7f\\]", url):
        raise IntakeError("Enter a valid publisher URL.")
    try:
        parts = urlsplit(url)
        if (parts.scheme == "https" and parts.hostname in HOSTS
                and parts.port in (None, 443) and parts.username is None
                and not parts.fragment):
            issuer = HOSTS[parts.hostname]
            if issuer == "NPCI" and parts.path.rstrip("/").lower() == "/circulars/upi":
                raise IntakeError(
                    "This NPCI URL lists UPI circulars. Open it in your browser, "
                    "choose the circular you need, and paste its direct PDF link here."
                )
            return issuer
    except IntakeError:
        raise
    except ValueError:
        pass
    raise IntakeError("Use an HTTPS URL on an approved RBI or NPCI host.")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def connect_public(address, timeout, source_address):
    host, port = address
    deadline = monotonic() + timeout
    resolved = SimpleQueue()

    def lookup():
        try:
            resolved.put((True, socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
        except Exception as exc:
            resolved.put((False, exc))

    Thread(target=lookup, daemon=True).start()
    try:
        success, results = resolved.get(timeout=max(0, deadline - monotonic()))
    except Empty as exc:
        raise IntakeError("Publisher retrieval timed out.") from exc
    if not success:
        raise results
    if not results or any(not ip_address(row[4][0]).is_global for row in results):
        raise IntakeError("The publisher did not resolve to a public address.")
    last_error = None
    for family, socktype, protocol, _, endpoint in results:
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        connection = socket.socket(family, socktype, protocol)
        try:
            connection.settimeout(remaining)
            if source_address:
                connection.bind(source_address)
            connection.connect(endpoint)
            return connection
        except OSError as exc:
            connection.close()
            last_error = exc
    raise OSError("Publisher connection failed.") from last_error


class PublisherConnection(HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = connect_public


class PublisherHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        return self.do_open(PublisherConnection, req, context=self._context)


def fetch(url):
    issuer = publisher(url)
    opener = build_opener(ProxyHandler({}), NoRedirect(), PublisherHTTPSHandler())
    deadline = monotonic() + 15
    for _ in range(5):
        if publisher(url) != issuer:
            raise IntakeError("The redirect changes publishers.")
        try:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise IntakeError("Publisher retrieval timed out.")
            request = Request(url, headers={"User-Agent": "CircularImpactAnalyzer/0.1",
                                            "Accept": "application/pdf, text/html;q=0.9",
                                            "Accept-Encoding": "identity"})
            with opener.open(request, timeout=min(5, remaining)) as response:
                media = response.headers.get_content_type()
                if media not in {"text/html", "application/pdf"}:
                    raise IntakeError("The publisher response must be HTML or PDF.")
                if media == "text/html" and (charset := response.headers.get_content_charset()):
                    media += f"; charset={charset}"
                chunks = bytearray()
                while True:
                    if monotonic() >= deadline:
                        raise IntakeError("Publisher retrieval timed out.")
                    block = response.read1(min(65536, MAX_BYTES + 1 - len(chunks)))
                    if not block:
                        return url, media, bytes(chunks)
                    chunks.extend(block)
                    if len(chunks) > MAX_BYTES:
                        raise IntakeError("The publisher response exceeds 8 MiB.")
        except HTTPError as exc:
            with exc:
                if exc.code == 403:
                    raise PublisherRefused(
                        f"{issuer} refused the import (HTTP 403). Download the publication "
                        "in your browser, then use Upload a downloaded PDF below."
                    ) from exc
                location = exc.headers.get("Location")
                if exc.code not in {301, 302, 303, 307, 308} or not location:
                    raise IntakeError(f"The publisher returned HTTP {exc.code}.") from exc
                url = urljoin(url, location)
        except (URLError, OSError, ValueError) as exc:
            if isinstance(exc, IntakeError):
                raise
            raise IntakeError("The publisher could not be reached.") from exc
    raise IntakeError("The publisher returned too many redirects.")


class DocumentParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ignored_depth = 0
        self.field = None
        self.link_depth = 0
        self.heading = []
        self.title = []
        self.text = []
        self.substantive = []
        self.meta = {}

    def handle_starttag(self, tag, attrs):
        if self.ignored_depth:
            if tag not in HTML_VOID_ELEMENTS:
                self.ignored_depth += 1
            return
        values = dict(attrs)
        marker = " ".join(values.get(key, "") for key in ("id", "class"))
        if tag in BOILERPLATE_TAGS or BOILERPLATE_MARKERS.search(marker):
            self.ignored_depth = 1
        elif tag == "a":
            self.link_depth += 1
        elif tag in {"h1", "title"}:
            self.field = tag
        elif tag == "meta":
            name = values.get("name") or values.get("property")
            if name and values.get("content"):
                self.meta[name.lower()] = values["content"].strip()

    def handle_endtag(self, tag):
        if self.ignored_depth:
            if tag not in HTML_VOID_ELEMENTS:
                self.ignored_depth -= 1
        elif tag == "a" and self.link_depth:
            self.link_depth -= 1
        elif tag == self.field:
            self.field = None

    def handle_data(self, data):
        if self.ignored_depth:
            return
        clean = " ".join(data.split())
        if clean:
            self.text.append(clean)
            if not self.link_depth:
                self.substantive.append(clean)
            if self.field == "h1":
                self.heading.append(clean)
            elif self.field == "title":
                self.title.append(clean)


@dataclass(frozen=True)
class Publication:
    title: str | None
    reference: str | None
    publication_date: str | None
    text: str
    status: str


def parse_publication(raw, media):
    if not isinstance(raw, bytes) or isinstance(raw, bytearray) or not raw:
        raise IntakeError("The publication payload is invalid.", "evidence_malformed")
    if len(raw) > MAX_BYTES:
        raise IntakeError("The publication exceeds 8 MiB.", "payload_too_large")
    if not isinstance(media, str) or not media or len(media) > 256 or any(ord(char) < 32 for char in media):
        raise IntakeError("The publication content type is invalid.", "evidence_malformed")
    media_type, _, parameters = media.partition(";")
    media_type = media_type.strip().lower()
    if media_type == "application/pdf":
        if not raw.startswith(b"%PDF-"):
            raise IntakeError("The publisher response is not a valid PDF header.", "evidence_malformed")
        return Publication(None, None, None, "", "PDF extraction pending")
    if media_type != "text/html" or not raw.strip():
        raise IntakeError("The publisher response does not contain supported content.", "unsupported_evidence")
    parser = DocumentParser()
    charset_match = re.search(r"\bcharset\s*=\s*[\"']?([A-Za-z0-9._-]+)", parameters, re.IGNORECASE)
    charset = charset_match.group(1) if charset_match else "utf-8"
    try:
        decoded = raw.decode(charset, errors="replace")
    except LookupError:
        decoded = raw.decode("utf-8", errors="replace")
    parser.feed(decoded)
    parser.close()
    text = "\n".join(parser.text)
    reference = parser.meta.get("dc.identifier") or parser.meta.get("circular-reference")
    title = parser.meta.get("og:title") or " ".join(parser.heading or parser.title)
    substantive_words = re.findall(r"\b[\w'-]{2,}\b", " ".join(parser.substantive))
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise IntakeError("The extracted publication text exceeds the direct processing limit.", "payload_too_large")
    return Publication(title[:300] or None, reference,
                       parser.meta.get("article:published_time") or parser.meta.get("dc.date"),
                       text, "Text available" if len(substantive_words) >= MIN_SUBSTANTIVE_WORDS else "Needs manual inspection")


def parse_result_identity(source_digest, source_version, body_text, parse_status,
                          parser_version=PARSER_VERSION, configuration_version=CONFIGURATION_VERSION):
    """Return stable, non-content-bearing identity and digest for parsed evidence."""
    if (not isinstance(source_digest, str) or not re.fullmatch(r"[a-f0-9]{64}", source_digest)
            or not isinstance(source_version, int) or isinstance(source_version, bool) or source_version < 1
            or not isinstance(body_text, str) or not isinstance(parse_status, str)):
        raise IntakeError("The parse result identity is invalid.", "evidence_malformed")
    parsed_digest = sha256(body_text.encode("utf-8")).hexdigest()
    identity_material = json.dumps({
        "source_digest": source_digest, "source_version": source_version,
        "parse_digest": parsed_digest, "parse_status": parse_status,
        "parser_version": parser_version, "configuration_version": configuration_version,
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"parse_{sha256(identity_material).hexdigest()[:32]}", parsed_digest


class Store:
    def __init__(self, path, artifact_store=None, workspace_key=None):
        self.path = path
        self.dialect = "sqlite"
        self.artifact_store = artifact_store or LocalArtifactStore(Path(path).with_name("artifacts"))
        apply_migrations(self.connect, self.dialect)
        database_path = Path(self.path)
        if database_path.is_file():
            database_path.chmod(0o600)
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO workspace_identity VALUES (1, ?)", (sha256(str(database_path).encode()).hexdigest()[:32],))
            default_workspace = db.execute("SELECT key FROM workspace_identity WHERE singleton=1").fetchone()[0]
            self._explicit_workspace = workspace_key is not None
            self.workspace_key = workspace_key or default_workspace
            if not isinstance(self.workspace_key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", self.workspace_key):
                raise ValueError("Workspace key is invalid.")
            for table in ("source", "catalog_revision", "pilot_observation", "assessment_revision"):
                db.execute(f"UPDATE {table} SET workspace_key = ? WHERE workspace_key IS NULL", (default_workspace,))
        self._backfill_parse_results()
        self._backfill_artifacts()

    def _refresh_workspace(self):
        if not getattr(self, "_explicit_workspace", False):
            with closing(self.connect()) as db:
                row = db.execute("SELECT key FROM workspace_identity WHERE singleton=1").fetchone()
            if row:
                self.workspace_key = row["key"]

    def scoped(self, workspace_key):
        """Return a lightweight view over this database for one logical workspace."""
        if not isinstance(workspace_key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", workspace_key):
            raise ValueError("Workspace key is invalid.")
        view = object.__new__(type(self))
        view.path = self.path
        view.dialect = self.dialect
        view.artifact_store = self.artifact_store
        view.workspace_key = workspace_key
        view._explicit_workspace = True
        if hasattr(self, "_connector"):
            view._connector = self._connector
        return view

    def _backfill_artifacts(self):
        """Protect pre-object-store source rows before serving the workspace."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT * FROM source WHERE workspace_key = ? ORDER BY id", (self.workspace_key,)).fetchall()
            for source in rows:
                original = db.execute(
                    "SELECT 1 FROM artifact WHERE workspace_key = ? AND source_id = ? AND artifact_type = 'source-original' LIMIT 1",
                    (self.workspace_key, source["id"]),
                ).fetchone()
                if not original:
                    record_artifact(
                        db,
                        self.artifact_store,
                        ArtifactScope(self.workspace_key, "source-original", source_id=source["id"]),
                        source["raw"],
                        source["content_type"],
                        {"kind": "source-original", "source_id": source["id"], "source_version": source["version"], "publisher": source["publisher"],
                         "parse_result_id": source["parse_result_id"], "backfilled": True},
                        source["imported_at"],
                    )
                if source["body_text"]:
                    parsed = db.execute(
                    "SELECT 1 FROM artifact WHERE workspace_key = ? AND source_id = ? AND artifact_type = 'source-parsed' LIMIT 1",
                        (self.workspace_key, source["id"]),
                    ).fetchone()
                    if not parsed:
                        record_artifact(
                            db,
                            self.artifact_store,
                            ArtifactScope(self.workspace_key, "source-parsed", source_id=source["id"]),
                            source["body_text"].encode("utf-8"),
                            "text/plain; charset=utf-8",
                            {"kind": "source-parsed", "source_id": source["id"], "source_version": source["version"],
                             "status": source["parse_status"], "parse_result_id": source["parse_result_id"],
                             "parse_result_digest": source["parse_result_digest"], "parser_version": source["parser_version"],
                             "configuration_version": source["configuration_version"], "backfilled": True},
                            source["imported_at"],
                        )

    def _backfill_parse_results(self):
        """Assign identity to parsed legacy rows without changing their evidence."""
        with closing(self.connect()) as db, db:
            rows = db.execute(
                "SELECT id, version, digest, body_text, parse_status FROM source "
                "WHERE workspace_key = ? AND body_text <> '' AND parse_result_id IS NULL",
                (self.workspace_key,),
            ).fetchall()
            for source in rows:
                parse_id, parse_digest = parse_result_identity(
                    source["digest"], source["version"], source["body_text"], source["parse_status"]
                )
                db.execute(
                    "UPDATE source SET parse_result_id=?, parse_result_digest=?, parser_version=?, configuration_version=?, blocker_code=NULL WHERE id=? AND workspace_key=? AND parse_result_id IS NULL",
                    (parse_id, parse_digest, PARSER_VERSION, CONFIGURATION_VERSION, source["id"], self.workspace_key),
                )
                db.execute(
                    "UPDATE durable_job SET parse_result_id=? WHERE workspace_key=? AND source_id=? AND source_version=? AND source_digest=? AND parse_result_id IS NULL",
                    (parse_id, self.workspace_key, source["id"], source["version"], source["digest"]),
                )

    def link_supplied_url(self, source_id, url, context=None):
        self._refresh_workspace()
        require_context(context, self)
        publisher(url)
        with closing(self.connect()) as db, db:
            db.execute("""
                INSERT OR IGNORE INTO supplied_source_link (source_id, url)
                SELECT id, ? FROM source
                WHERE id = ? AND workspace_key = ? AND publisher = 'Customer supplied'
            """, (url, source_id, self.workspace_key))

    def saved_sources_for_url(self, url, context=None):
        self._refresh_workspace()
        require_context(context, self)
        with closing(self.connect()) as db:
            return db.execute("""
                SELECT s.id, s.version, s.imported_at, s.publisher
                FROM source AS s
                WHERE s.workspace_key = ? AND (s.source_url = ? OR s.final_url = ?
                    OR EXISTS (
                        SELECT 1 FROM supplied_source_link AS l
                        WHERE l.source_id = s.id AND l.url = ?
                    ))
                ORDER BY s.id DESC
            """, (self.workspace_key, url, url, url)).fetchall()

    def supplied_urls(self, source_id, context=None):
        self._refresh_workspace()
        require_context(context, self)
        with closing(self.connect()) as db:
            return [row["url"] for row in db.execute(
                "SELECT l.url FROM supplied_source_link AS l JOIN source AS s ON s.id = l.source_id WHERE s.workspace_key = ? AND l.source_id = ? ORDER BY l.url",
                (self.workspace_key, source_id),
            )]

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def schema_ready(self):
        return Path(self.path).is_file() and schema_ready(self.connect, self.dialect)

    def save(self, source_url, final_url, issuer, media, raw, context=None):
        self._refresh_workspace()
        require_context(context, self)
        if not isinstance(raw, bytes) or isinstance(raw, bytearray):
            raise IntakeError("The publication payload is invalid.", "evidence_malformed")
        if len(raw) > MAX_BYTES:
            raise IntakeError("The publication exceeds 8 MiB.", "payload_too_large")
        if not isinstance(media, str) or media.partition(";")[0].strip().lower() not in {"text/html", "application/pdf"}:
            raise IntakeError("The publication content type is unsupported.", "unsupported_evidence")
        document = parse_publication(raw, media)
        digest = sha256(raw).hexdigest()
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT id FROM source WHERE workspace_key = ? AND digest = ?", (self.workspace_key, digest)).fetchone()
            if existing:
                return existing["id"], False
            version = db.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 FROM source WHERE workspace_key = ? AND final_url = ?",
                (self.workspace_key, final_url),
            ).fetchone()[0]
            parse_id = parse_digest = None
            if document.text:
                parse_id, parse_digest = parse_result_identity(digest, version, document.text, document.status)
            insert_sql = """
                INSERT INTO source (workspace_key, publisher, source_url, final_url, version, content_type,
                                    digest, raw, title, reference, publication_date, body_text, parse_status,
                                    parse_result_id, parse_result_digest, parser_version, configuration_version, blocker_code)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            if self.dialect == "postgres":
                insert_sql += " RETURNING id"
            cursor = db.execute(insert_sql, (self.workspace_key, issuer, source_url, final_url, version, media, digest, raw, document.title,
                                              document.reference, document.publication_date, document.text, document.status,
                                              parse_id, parse_digest, PARSER_VERSION if parse_id else None,
                                              CONFIGURATION_VERSION if parse_id else None, None if parse_id else "parse_pending"))
            identifier = cursor.fetchone()[0] if self.dialect == "postgres" else cursor.lastrowid
            record_artifact(
                db,
                self.artifact_store,
                ArtifactScope(self.workspace_key, "source-original", source_id=identifier),
                raw,
                media,
                {"kind": "source-original", "source_id": identifier, "source_version": version, "publisher": issuer,
                 "parse_result_id": parse_id},
            )
            return identifier, True

    def extract_pdf(self, source_id, context=None):
        self._refresh_workspace()
        require_context(context, self)
        from .pdf import first_page_metadata, format_pdf_pages, read_pdf

        source = self.get(source_id, context=context)
        if not source or source["content_type"].partition(";")[0].strip().lower() != "application/pdf":
            return False
        if source["body_text"]:
            return True
        try:
            result = read_pdf(source["raw"])
        except (ValueError, IntakeError) as exc:
            with closing(self.connect()) as db, db:
                db.execute(
                    "UPDATE source SET parse_status=?, blocker_code=? WHERE id=? AND workspace_key=? AND body_text=''",
                    ("PDF extraction failed · retry available", getattr(exc, "code", "evidence_unavailable"), source_id, self.workspace_key),
                )
            raise IntakeError(str(exc), getattr(exc, "code", "evidence_unavailable")) from exc
        pages = result["pages"]
        body, status = format_pdf_pages(result)
        title, reference, date = first_page_metadata(pages[0] if pages else "")
        parse_id, parse_digest = parse_result_identity(source["digest"], source["version"], body, status)
        with closing(self.connect()) as db, db:
            db.execute("""
                UPDATE source SET body_text = ?, parse_status = ?,
                    title = COALESCE(title, ?), reference = COALESCE(reference, ?),
                    publication_date = COALESCE(publication_date, ?),
                    parse_result_id = ?, parse_result_digest = ?, parser_version = ?,
                    configuration_version = ?, blocker_code = NULL
                WHERE id = ? AND workspace_key = ? AND body_text = ''
            """, (body, status, title, reference, date, parse_id, parse_digest, PARSER_VERSION,
                   CONFIGURATION_VERSION, source_id, self.workspace_key))
            record_artifact(
                db,
                self.artifact_store,
                ArtifactScope(self.workspace_key, "source-parsed", source_id=source_id),
                body.encode("utf-8"),
                "text/plain; charset=utf-8",
                {"kind": "source-parsed", "source_id": source_id, "source_version": source["version"],
                 "status": status, "parse_result_id": parse_id, "parse_result_digest": parse_digest,
                 "parser_version": PARSER_VERSION, "configuration_version": CONFIGURATION_VERSION},
            )
        return True

    def get(self, source_id, context=None):
        self._refresh_workspace()
        require_context(context, self)
        with closing(self.connect()) as db:
            return db.execute("SELECT * FROM source WHERE id = ? AND workspace_key = ?", (source_id, self.workspace_key)).fetchone()

    def list(self, context=None):
        self._refresh_workspace()
        require_context(context, self)
        with closing(self.connect()) as db:
            return db.execute("""
                SELECT id, publisher, title, reference, publication_date, version, parse_status
                FROM source WHERE workspace_key = ? ORDER BY id DESC
            """, (self.workspace_key,)).fetchall()
