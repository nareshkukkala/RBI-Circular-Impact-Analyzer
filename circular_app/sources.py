"""Publisher intake and immutable version storage for the local workspace."""
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPSConnection
from ipaddress import ip_address
import re
from queue import Empty, SimpleQueue
import socket
import sqlite3
from time import monotonic
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener


HOSTS = {
    "rbi.org.in": "RBI",
    "www.rbi.org.in": "RBI",
    "npci.org.in": "NPCI",
    "www.npci.org.in": "NPCI",
}
MAX_BYTES = 8 * 1024 * 1024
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
    media_type, _, parameters = media.partition(";")
    if media_type == "application/pdf":
        if not raw.startswith(b"%PDF-"):
            raise IntakeError("The publisher response is not a valid PDF header.")
        return Publication(None, None, None, "", "PDF extraction pending")
    if media_type != "text/html" or not raw.strip():
        raise IntakeError("The publisher response does not contain supported content.")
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
    return Publication(title[:300] or None, reference,
                       parser.meta.get("article:published_time") or parser.meta.get("dc.date"),
                       text, "Text available" if len(substantive_words) >= MIN_SUBSTANTIVE_WORDS else "Needs manual inspection")


class Store:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS source (
                    id INTEGER PRIMARY KEY,
                    publisher TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    final_url TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    content_type TEXT NOT NULL,
                    digest TEXT NOT NULL UNIQUE,
                    raw BLOB NOT NULL,
                    title TEXT,
                    reference TEXT,
                    publication_date TEXT,
                    body_text TEXT NOT NULL,
                    parse_status TEXT NOT NULL,
                    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (final_url, version)
                )
            """)

        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS supplied_source_link (
                    source_id INTEGER NOT NULL REFERENCES source(id),
                    url TEXT NOT NULL,
                    PRIMARY KEY (source_id, url)
                )
            """)

    def link_supplied_url(self, source_id, url):
        publisher(url)
        with closing(self.connect()) as db, db:
            db.execute("""
                INSERT OR IGNORE INTO supplied_source_link (source_id, url)
                SELECT id, ? FROM source WHERE id = ? AND publisher = 'Customer supplied'
            """, (url, source_id))

    def saved_sources_for_url(self, url):
        with closing(self.connect()) as db:
            return db.execute("""
                SELECT s.id, s.version, s.imported_at, s.publisher
                FROM source AS s
                WHERE s.source_url = ? OR s.final_url = ?
                    OR EXISTS (
                        SELECT 1 FROM supplied_source_link AS l
                        WHERE l.source_id = s.id AND l.url = ?
                    )
                ORDER BY s.id DESC
            """, (url, url, url)).fetchall()

    def supplied_urls(self, source_id):
        with closing(self.connect()) as db:
            return [row["url"] for row in db.execute(
                "SELECT url FROM supplied_source_link WHERE source_id = ? ORDER BY url",
                (source_id,),
            )]

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    def save(self, source_url, final_url, issuer, media, raw):
        document = parse_publication(raw, media)
        digest = sha256(raw).hexdigest()
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT id FROM source WHERE digest = ?", (digest,)).fetchone()
            if existing:
                return existing["id"], False
            version, = db.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 FROM source WHERE final_url = ?",
                (final_url,),
            ).fetchone()
            cursor = db.execute("""
                INSERT INTO source (publisher, source_url, final_url, version, content_type,
                                    digest, raw, title, reference, publication_date, body_text, parse_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (issuer, source_url, final_url, version, media, digest, raw, document.title,
                  document.reference, document.publication_date, document.text, document.status))
            return cursor.lastrowid, True

    def extract_pdf(self, source_id):
        from .pdf import first_page_metadata, format_pdf_pages, read_pdf

        source = self.get(source_id)
        if not source or source["content_type"] != "application/pdf":
            return False
        if source["body_text"]:
            return True
        try:
            result = read_pdf(source["raw"])
        except ValueError as exc:
            with closing(self.connect()) as db, db:
                db.execute(
                    "UPDATE source SET parse_status=? WHERE id=? AND body_text=''",
                    ("PDF extraction failed · retry available", source_id),
                )
            raise IntakeError(str(exc)) from exc
        pages = result["pages"]
        body, status = format_pdf_pages(result)
        title, reference, date = first_page_metadata(pages[0] if pages else "")
        with closing(self.connect()) as db, db:
            db.execute("""
                UPDATE source SET body_text = ?, parse_status = ?,
                    title = COALESCE(title, ?), reference = COALESCE(reference, ?),
                    publication_date = COALESCE(publication_date, ?)
                WHERE id = ? AND body_text = ''
            """, (body, status, title, reference, date, source_id))
        return True

    def get(self, source_id):
        with closing(self.connect()) as db:
            return db.execute("SELECT * FROM source WHERE id = ?", (source_id,)).fetchone()

    def list(self):
        with closing(self.connect()) as db:
            return db.execute("""
                SELECT id, publisher, title, reference, publication_date, version, parse_status
                FROM source ORDER BY id DESC
            """).fetchall()
