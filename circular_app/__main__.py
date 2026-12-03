import argparse
from contextlib import closing
import json
from email import policy
from email.parser import BytesParser
from hmac import compare_digest
from html import escape
from pathlib import Path
import os
import re
from secrets import token_urlsafe
import sqlite3
import time
from urllib.parse import parse_qs
from wsgiref.simple_server import make_server

from .sources import MAX_BYTES, IntakeError, PublisherRefused, Store, fetch, publisher
from .artifacts import ArtifactError, ArtifactScope, read_artifact, record_from_row
from .workflow import Workflow, active_stories, linked_gap_ids
from .access import Account, account_for_identity, authenticate, configured_accounts
from .catalog import Catalog
from .pilot import Pilot
from .scenarios import ScenarioError, ScenarioService
from .security_acceptance import SecurityAcceptanceError, SecurityAcceptanceService
from .recovery_performance import RecoveryPerformanceError, RecoveryPerformanceService
from .pilot_release import PilotReleaseError, PilotReleaseService
from .memberships import MembershipError, MembershipStore
from .inspection import source_view
from . import workspace
from .identity import IdentityError, utc_timestamp
from .telemetry import emit, emit_authentication, emit_request, request_id
from .authorization import AuthorizationDenied, active_workspace_choices, local_context, resolve_context, denial_evidence
from .jobs import DurableJobService, JobError
from .delivery import JiraIntegrationError, JiraIntegrationService, JiraMappingService


_DEFAULT_RETENTION = object()
REQUIRED_RUNTIME_TABLES = frozenset({
    "source", "supplied_source_link", "workspace_identity", "assessment_revision",
    "catalog_revision", "pilot_observation", "artifact", "retention_run", "retention_event", "recovery_drill",
    "workspace_membership", "membership_audit",
    "durable_job", "durable_job_stage", "durable_job_audit",
    "jira_integration_revision", "jira_integration_audit", "jira_mapping_revision", "jira_preview_snapshot",
    "jira_creation_intent", "jira_dispatch_attempt", "jira_dispatch_outcome", "jira_dispatch_audit",
    "jira_reconciliation_evidence", "jira_reconciliation_decision", "scenario_manifest", "scenario_run",
    "security_acceptance_manifest", "security_acceptance_result", "recovery_performance_acceptance",
    "pilot_release_decision", "pilot_release_attestation", "pilot_release_exception",
})


def page(title, body, show_logout=True, role=None):
    logout_link = '<a href="/logout" style="float:right;margin-left:16px;">Sign out</a>' if show_logout else ''
    role_badge = ''
    if role:
        colors = {"analyst": "#3b3a8f", "compliance": "#814507", "product": "#256029", "operations": "#9a3412", "audit": "#6b46c1"}
        color = colors.get(role, "#3b3a8f")
        role_badge = f'<span style="float:right;margin-left:16px;background:{color};color:white;padding:4px 10px;border-radius:4px;font-size:12px;font-weight:600;">{role.upper()}</span>'
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport"
content="width=device-width,initial-scale=1"><title>{escape(title)} | Circular Impact Analyzer</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;font:15px/1.6 system-ui,sans-serif;color:#182340;background:#f1f3f8}}
header{{background:#1c2846;color:white;padding:16px clamp(16px,5vw,56px);font-weight:700}}
header a{{color:white}} main{{max-width:1100px;margin:auto;padding:28px clamp(16px,5vw,56px)}}
.workspace-picker{{float:right;margin-left:16px;font-weight:400}}.workspace-picker form{{display:flex;align-items:center;gap:6px}}
.workspace-picker label{{font-size:12px}}.workspace-picker select,.workspace-picker button{{padding:4px 7px;font-size:12px}}
.workspace-error{{display:block;color:#ffd8d8;font-size:12px}}
h1{{font-size:clamp(27px,5vw,42px);line-height:1.12;margin:8px 0 18px}}h2{{font-size:20px}}
a{{color:#3b3a8f;text-underline-offset:3px}}:focus-visible{{outline:3px solid #5748c2;outline-offset:3px}}
section{{padding:18px 24px;margin:18px 0;background:white;border:1px solid #d6dbe7;border-radius:8px}}
label{{font-weight:650;display:block}}input,select,textarea,button{{font:inherit;padding:10px 12px;border:1px solid #8995b1;border-radius:6px}}
select,textarea{{display:block;max-width:100%;margin:5px 0 7px}}details{{padding:8px 0}}input{{width:min(100%,620px);margin:5px 0 7px}}button{{background:#3b3a8f;color:white;cursor:pointer}}
small,.muted{{color:#495670}}.error{{border-left:4px solid #814507;background:#fff3d7;padding:10px 14px}}
.table{{overflow:auto}}table{{border-collapse:collapse;width:100%;text-align:left}}td,th{{padding:10px;border-bottom:1px solid #d6dbe7}}
dt{{font-weight:650}}dd{{margin:0 0 10px;overflow-wrap:anywhere}}pre{{font:inherit;white-space:pre-wrap;overflow-wrap:anywhere}}
</style></head><body><header><a href="/">RBI Circular Impact Analyzer</a>{role_badge}{logout_link}</header>
<main><h1>{escape(title)}</h1>{body}</main></body></html>""".encode()


def register(store, csrf, error="", url="", saved_sources=(), role=None, jira_settings_access=False, context=None):
    entries = store.list(context=context)
    rows = "".join(
        f'<tr><td><a href="/sources/{entry["id"]}">{escape(entry["title"] or "Title unavailable")}</a>'
        f'<br><small>{escape(entry["reference"] or "Reference unavailable")}</small></td>'
        f'<td>{escape(entry["publisher"])}</td><td>v{entry["version"]}</td>'
        f'<td>{escape(entry["parse_status"])}</td></tr>'
        for entry in entries
    )
    catalog = (
        f'<div class="table"><table><thead><tr><th scope="col">Publication</th>'
        '<th scope="col">Publisher</th><th scope="col">Version</th>'
        f'<th scope="col">Status</th></tr></thead><tbody>{rows}</tbody></table></div>'
        if rows else '<p class="muted">No publications registered. Import an official circular to begin.</p>'
    )
    alert = f'<p role="alert" class="error">{escape(error)}</p>' if error else ""
    supplied_url = ""
    if error and url:
        try:
            publisher(url)
        except IntakeError:
            pass
        else:
            supplied_url = escape(url)
            alert += (
                f'<p><a href="{supplied_url}" target="_blank" rel="noopener noreferrer">'
                'Open this publication in your browser</a>, then upload the downloaded PDF below.</p>'
            )
    if saved_sources:
        saved_links = "".join(
            f'<li><a href="/sources/{source["id"]}">Open saved source version {source["version"]}</a>'
            f' — {escape(source["publisher"])} — saved {escape(source["imported_at"])} UTC</li>'
            for source in saved_sources
        )
        alert += (
            '<p>Saved copies associated with this URL. Their current publisher version could not be checked.</p>'
            f'<ul>{saved_links}</ul>'
        )
    return page("Assessment register", f"""
<p class="muted">Local workspace for registering and inspecting official circulars.</p>
{workspace.register_link()}{' · <a href="/settings/jira">Jira sandbox settings</a>' if jira_settings_access else ''}
<section aria-labelledby="import"><h2 id="import">Register a circular</h2>{alert}
<form action="/sources" method="post">
<input type="hidden" name="token" value="{csrf}">
<label for="url">Direct RBI or NPCI publication URL</label>
<input id="url" name="url" type="url" required maxlength="2048" value="{escape(url)}" placeholder="https://www.rbi.org.in/...">
<button type="submit">Import circular</button>
<p><small>For NPCI, choose a circular from the <a href="https://www.npci.org.in/circulars/upi" target="_blank" rel="noopener noreferrer">UPI circulars list (opens in a new tab)</a> and copy its PDF link.</small></p>
</form>
<h2>Upload a downloaded PDF</h2>
<p class="muted" id="upload-help">Use this when the publisher refuses URL import. The record will show customer-supplied provenance and unverified publisher status.</p>
<form action="/uploads" method="post" enctype="multipart/form-data">
<input type="hidden" name="token" value="{csrf}">
<input type="hidden" name="publisher_url" value="{supplied_url}">
<label for="pdf">PDF file</label>
<input id="pdf" name="pdf" type="file" accept=".pdf,application/pdf" required aria-describedby="upload-help">
<button type="submit">Upload PDF</button>
</form></section><section aria-labelledby="catalog"><h2 id="catalog">Registered publications</h2>{catalog}</section>""", role=role)

def details(source, duplicate, csrf, error="", supplied_urls=(), role=None):
    if source["publisher"] == "Customer supplied":
        origin = (("Uploaded filename", source["source_url"]),
                  ("Publisher verification", "Unverified"),
                  *(("Submitted publisher URL", url) for url in supplied_urls))
    else:
        origin = (("Submitted URL", source["source_url"]), ("Publisher URL", source["final_url"]))
    labels = (
        ("Publisher", source["publisher"]), ("Circular reference", source["reference"]),
        ("Publication date", source["publication_date"]), ("Imported UTC", source["imported_at"]),
        *origin,
        ("Content hash (SHA-256)", source["digest"]), ("Parse status", source["parse_status"]),
    )
    fields = "".join(f"<dt>{label}</dt><dd>{escape(value or 'Unavailable')}</dd>"
                     for label, value in labels)
    note = '<p role="status">This content is already registered.</p>' if duplicate else ""
    text = source_view(source)
    source_id = source["id"]
    extraction = ""
    if source["content_type"] == "application/pdf":
        if source["body_text"]:
            extraction = '<p class="muted">Check extracted text and metadata against the original, especially OCR pages.</p>'
        else:
            extraction = f"""
<form action="/sources/{source_id}/extract" method="post">
<input type="hidden" name="token" value="{csrf}">
<button type="submit">Extract PDF text</button>
</form>
<p class="muted">Extraction runs locally. Scans may require Poppler and Tesseract, and processing can take several minutes.</p>"""
    if error:
        extraction = f'<p role="alert" class="error">{escape(error)}</p>' + extraction
    return page(source["title"] or "Publication details", f"""
<a href="/">Back to assessment register</a>{note}
<section><h2>Source version {source['version']}</h2><dl>{fields}</dl>
<a href="/sources/{source_id}/original">Download original publication</a></section>
<section><h2>Extracted text</h2>{extraction}{text}</section>""", role=role)


def multipart_fields(env, csrf, allowed):
    content_type = env.get("CONTENT_TYPE", "")
    if (not content_type.lower().startswith("multipart/form-data;")
            or len(content_type) > 512 or not content_type.isascii()
            or any(ord(ch) < 32 for ch in content_type)):
        raise IntakeError("Choose a PDF file to upload.")
    try:
        length = int(env.get("CONTENT_LENGTH") or 0)
    except ValueError as exc:
        raise IntakeError("Invalid upload request.") from exc
    if not 0 < length <= MAX_BYTES + 16384:
        raise IntakeError("Upload a PDF no larger than 8 MiB.")
    body = env["wsgi.input"].read(length)
    if len(body) != length:
        raise IntakeError("The upload was interrupted. Choose the PDF and try again.")
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + content_type.encode("ascii") + b"\r\n\r\n" + body
    )
    parts = list(message.iter_parts())
    fields = {part.get_param("name", header="content-disposition"): part for part in parts}
    if message.defects or len(parts) != len(fields) or not {"token", "pdf"} <= fields.keys() or not fields.keys() <= allowed:
        raise IntakeError("Choose a single PDF file to upload.")
    token = fields["token"].get_payload(decode=True) or b""
    if not compare_digest(token, csrf.encode()):
        raise PermissionError
    return fields


def pdf_attachment(file):
    filename = (file.get_filename() or "").replace(chr(92), "/").rsplit("/", 1)[-1]
    filename = "".join(ch for ch in filename if ch.isprintable())[:255]
    payload = file.get_payload(decode=True) or b""
    if not filename.lower().endswith(".pdf") or not payload.startswith(b"%PDF-"):
        raise IntakeError("Choose a valid PDF file.")
    if len(payload) > MAX_BYTES:
        raise IntakeError("Upload a PDF no larger than 8 MiB.")
    return filename, payload


def multipart_text(part):
    try:
        return (part.get_payload(decode=True) or b"").decode("utf-8")
    except UnicodeError as exc:
        raise IntakeError("Enter valid UTF-8 text.") from exc


def uploaded_pdf(env, csrf):
    fields = multipart_fields(env, csrf, {"token", "pdf", "publisher_url"})
    filename, payload = pdf_attachment(fields["pdf"])
    supplied_url = ""
    if "publisher_url" in fields:
        supplied_url = multipart_text(fields["publisher_url"])
        if supplied_url:
            publisher(supplied_url)
    return filename, payload, supplied_url



def pin_catalog(catalog, fields, context=None):
    fields.pop("profile_snapshot", None)
    fields.pop("baseline_snapshot", None)
    for kind in ("profile", "baseline"):
        selection = fields.get(kind + "_pin", "")
        if not selection:
            continue
        if not re.fullmatch(r"[0-9]{1,18}:[0-9]{1,18}", selection):
            raise IntakeError("Choose a saved catalog version.")
        identifier, version = map(int, selection.split(":"))
        row = catalog.get(kind, identifier, version, context=context)
        if not row:
            raise IntakeError("The selected catalog version is unavailable.")
        data = row["data"]
        if kind == "profile":
            fields.update({key: data[key] for key in ("entity", "product", "owner", "classification")})
            fields["profile"] = "\n".join(
                f"{key.replace('_', ' ').capitalize()}: {data[key]}"
                for key in ("business_model", "role", "partner", "profile") if data[key]
            )
        else:
            if fields.get("product") != data["product"]:
                raise IntakeError("Select a baseline for the assessment product.")
            fields["baseline"] = data["text"]
        fields[kind + "_snapshot"] = {"id": identifier, "version": version, **data}


def urlencoded(env, limit=200000):
    length = int(env.get("CONTENT_LENGTH") or 0)
    if not 0 < length <= limit:
        raise ValueError("Invalid form size.")
    body = env["wsgi.input"].read(length)
    if len(body) != length:
        raise ValueError("Incomplete form.")
    return workspace.values(parse_qs(body.decode(), keep_blank_values=True, max_num_fields=32))

def application(store, password, retrieve=fetch, reviewer_passwords=None, named_accounts=None,
                audit_retention=_DEFAULT_RETENTION, logger=None, auth_mode="local",
                identity_verifier=None, job_publisher=None):
    if auth_mode not in {"local", "oidc"} or (auth_mode == "oidc" and identity_verifier is None):
        raise ValueError("Hosted identity configuration is required for OIDC authentication.")
    base_workflow = Workflow(store)
    if audit_retention is _DEFAULT_RETENTION:
        configured_retention = os.environ.get("RBI_AUDIT_RETENTION_DAYS", "")
        if configured_retention and not re.fullmatch(r"[1-9][0-9]{0,3}", configured_retention):
            raise ValueError("RBI_AUDIT_RETENTION_DAYS must be a positive day count up to 9999.")
        audit_cutoff = int(configured_retention) if configured_retention else None
    else:
        audit_cutoff = audit_retention
    base_catalog, base_pilot = Catalog(store), Pilot(store)
    base_security = SecurityAcceptanceService(store)
    base_recovery_performance = RecoveryPerformanceService(store)
    base_pilot_release = PilotReleaseService(store)
    base_scenarios = ScenarioService(store)
    base_memberships = MembershipStore(store)
    base_jobs = DurableJobService(store, publisher=job_publisher, logger=logger)
    accounts = named_accounts or [
        Account(role, role, secret) for role, secret in {"analyst": password, **(reviewer_passwords or {})}.items()
    ]
    csrf = token_urlsafe(32)

    def handle(env, start):
        request_started = time.perf_counter()
        request_marker = env["circular.request_id"]
        method, path = env["REQUEST_METHOD"], env["PATH_INFO"]
        account = None
        identity = None
        membership = None
        context = None
        workspace_choices = ()
        selection_fields = None
        store = base_workflow.store
        workflow = base_workflow
        catalog, pilot, scenarios, security, recovery_performance, pilot_release = (
            base_catalog, base_pilot, base_scenarios, base_security, base_recovery_performance, base_pilot_release
        )
        memberships = base_memberships
        jobs = base_jobs

        def respond(status, body=b"", content_type="text/html; charset=utf-8", extra=(), inline_pdf=False):
            status_code = int(status.split(" ", 1)[0])
            if account and workspace_choices and content_type.startswith("text/html"):
                picker = workspace.workspace_selector(workspace_choices, context.workspace_key if context else "", csrf)
                body = body.replace(b"</header>", picker.encode() + b"</header>", 1)
            if account and context and auth_mode == "oidc":
                extra = (*extra, ("Set-Cookie", f"workspace_key={context.workspace_key}; Path=/; HttpOnly; SameSite=Lax"))
            start(status, [
                ("Content-Type", content_type), ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                ("X-Request-ID", request_marker),
                ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                                            "form-action 'self'; frame-src 'self'; base-uri 'none'; " +
                                            ("frame-ancestors 'self'; sandbox" if inline_pdf else "frame-ancestors 'none'")),
                *extra,
            ])
            if logger:
                emit_request(
                    logger,
                    request_marker,
                    method,
                    path,
                    status_code,
                    "authenticated" if account else ("probe" if path.startswith("/health/") else "rejected"),
                    (time.perf_counter() - request_started) * 1000,
                )
            return [body]

        if method == "GET" and path == "/health/live":
            return respond("200 OK", b'{"status":"ok"}\n', "application/json; charset=utf-8")
        if method == "GET" and path == "/health/ready":
            try:
                if hasattr(store, "schema_ready"):
                    if not store.schema_ready():
                        raise sqlite3.OperationalError("required schema is unavailable")
                else:
                    if not Path(store.path).is_file():
                        raise sqlite3.OperationalError("database file is missing")
                    with closing(store.connect()) as db:
                        db.execute("SELECT 1").fetchone()
                        tables = {row[0] for row in db.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        )}
                        if not REQUIRED_RUNTIME_TABLES.issubset(tables):
                            raise sqlite3.OperationalError("required schema is unavailable")
            except Exception:
                emit(logger, "readiness.failed", request_id=request_marker, outcome="unavailable")
                return respond("503 Service Unavailable", b'{"status":"unavailable"}\n',
                               "application/json; charset=utf-8")
            return respond("200 OK", b'{"status":"ready"}\n', "application/json; charset=utf-8")

        authorization = env.get("HTTP_AUTHORIZATION", "")
        try:
            if auth_mode == "oidc":
                identity = identity_verifier.verify(authorization)
                if method == "POST" and path == "/workspace/select":
                    try:
                        selection_fields = urlencoded(env, 512)
                    except ValueError:
                        selection_fields = {}
                    requested_workspace = selection_fields.get("workspace_key", "").strip() or None
                else:
                    requested_workspace = env.get("HTTP_X_WORKSPACE_KEY", "").strip() or None
                    if requested_workspace is None:
                        for cookie in env.get("HTTP_COOKIE", "").split(";"):
                            name, separator, value = cookie.strip().partition("=")
                            if name == "workspace_key" and separator and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value):
                                requested_workspace = value
                                break
                workspace_choices = active_workspace_choices(store, identity.identity_reference, identity.issuer)
                try:
                    context = resolve_context(store, identity.identity_reference, identity.issuer,
                                              requested_workspace, request_id=request_marker)
                except AuthorizationDenied as selection_error:
                    if selection_error.code == "workspace_selection_required" and len(workspace_choices) > 1:
                        return respond("200 OK", page("Select workspace", workspace.workspace_selector(
                            workspace_choices, requested_workspace or "", csrf,
                            "Choose a workspace to continue."), show_logout=True))
                    if requested_workspace and len(workspace_choices) > 1:
                        return respond("200 OK", page("Select workspace", workspace.workspace_selector(
                            workspace_choices, "", csrf,
                            "That workspace is no longer available. Choose an active workspace."), show_logout=True))
                    membership = memberships.resolve(identity.identity_reference, identity.issuer)
                    if membership is not None or memberships.has_history(identity.identity_reference) or requested_workspace:
                        raise IdentityError
                    legacy_account = account_for_identity(accounts, identity)
                    if legacy_account is None:
                        raise IdentityError
                    membership = memberships.bootstrap_legacy(identity, legacy_account, request_marker)
                    if membership is None:
                        raise IdentityError
                    context = resolve_context(store, identity.identity_reference, identity.issuer,
                                              requested_workspace, request_id=request_marker)
                if context is None:
                    raise IdentityError
                membership = memberships.resolve(context.identity_ref, context.issuer)
                account = Account(context.identity_ref, context.role, "", context.entities, context.identity_ref)
                env["circular.identity"] = identity
                env["circular.identity_reference"] = identity.identity_reference
                emit_authentication(logger, request_marker, identity.identity_reference, "authenticated", utc_timestamp())
            else:
                account = authenticate(accounts, authorization)
                identity_reference = f"local:{account.name}" if account else None
                if account:
                    context = local_context(store, account, request_id=request_marker)
                emit_authentication(logger, request_marker, identity_reference,
                                    "authenticated" if account else "denied", utc_timestamp())
        except (IdentityError, AuthorizationDenied) as error:
            emit_authentication(logger, request_marker, None, getattr(error, "outcome", "denied"), utc_timestamp())
            emit(logger, "authorization.denied", **denial_evidence(error, request_marker))
        if account is None:
            if auth_mode == "oidc":
                return respond("401 Unauthorized", page("Sign in", "<p>Authentication required.</p>", show_logout=False),
                               extra=(("WWW-Authenticate", "Bearer"),))
            return respond("401 Unauthorized", page("Sign in", "<p>Use the local analyst credentials.</p>", show_logout=False),
                           extra=(("WWW-Authenticate", 'Basic realm="Circular workspace"'),))
        if context.workspace_key != store.workspace_key:
            store = store.scoped(context.workspace_key)
            workflow = Workflow(store)
            catalog, pilot = Catalog(store), Pilot(store)
            security = SecurityAcceptanceService(store)
            recovery_performance = RecoveryPerformanceService(store)
            pilot_release = PilotReleaseService(store)
            scenarios = ScenarioService(store)
            memberships = MembershipStore(store)
            jobs = DurableJobService(store, publisher=job_publisher, logger=logger)
            membership = memberships.resolve(context.identity_ref, context.issuer)
        if path == "/workspace/select":
            if not selection_fields or not compare_digest(selection_fields.get("token", "").encode(), csrf.encode()):
                return respond("403 Forbidden")
            return respond("303 See Other", extra=(("Location", "/"),))

        job_match = re.fullmatch(r"/jobs/(job_[a-f0-9]{32})", path)
        retry_match = re.fullmatch(r"/jobs/(job_[a-f0-9]{32})/retry", path)
        if method == "POST" and retry_match:
            try:
                fields = urlencoded(env, 20000)
            except (TypeError, ValueError, UnicodeError):
                return respond("400 Bad Request", b'{"error":"invalid_request"}\n', "application/json; charset=utf-8")
            if not compare_digest(fields.get("token", "").encode(), csrf.encode()):
                return respond("403 Forbidden", b'{"error":"access_denied"}\n', "application/json; charset=utf-8")
            try:
                result, created = jobs.retry(
                    retry_match[1],
                    context=context,
                    idempotency_key=fields.get("idempotency_key"),
                    stage=fields.get("stage") or None,
                    assessment_revision=int(fields["revision"]) if fields.get("revision") else None,
                    source_version=int(fields["source_version"]) if fields.get("source_version") else None,
                    source_digest=fields.get("source_digest") or None,
                    parser_version=fields.get("parser_version") or None,
                    model_version=fields.get("model_version") or None,
                    template_version=fields.get("template_version") or None,
                    configuration_version=fields.get("configuration_version") or None,
                    correlation_id=request_marker,
                )
            except AuthorizationDenied:
                return respond("404 Not Found", b'{"error":"unavailable"}\n', "application/json; charset=utf-8")
            except (JobError, ValueError) as exc:
                code = exc.code if isinstance(exc, JobError) else "invalid_request"
                status = "409 Conflict" if code in {"retry_conflict", "idempotency_conflict", "stale_input"} else "422 Unprocessable Entity"
                return respond(status, json.dumps({"error": code, "request_id": request_marker}).encode(), "application/json; charset=utf-8")
            return respond("202 Accepted" if created else "200 OK",
                           json.dumps({"job": result, "accepted": created}, separators=(",", ":")).encode(),
                           "application/json; charset=utf-8")
        if method == "GET" and job_match:
            try:
                result = jobs.status(job_match[1], context=context)
            except AuthorizationDenied:
                return respond("404 Not Found", b'{"error":"unavailable"}\n', "application/json; charset=utf-8")
            return respond("200 OK", json.dumps(result, separators=(",", ":")).encode(), "application/json; charset=utf-8")
        if method == "POST" and path == "/jobs":
            try:
                fields = urlencoded(env, 20000)
            except (TypeError, ValueError, UnicodeError):
                return respond("400 Bad Request", b'{"error":"invalid_request"}\n', "application/json; charset=utf-8")
            if not compare_digest(fields.get("token", "").encode(), csrf.encode()):
                return respond("403 Forbidden", b'{"error":"access_denied"}\n', "application/json; charset=utf-8")
            try:
                source_id = int(fields.get("source_id", "0"))
                assessment = int(fields["assessment"]) if fields.get("assessment") else None
                revision = int(fields["revision"]) if fields.get("revision") else None
                result, created = jobs.submit(
                    source_id, fields.get("stage", ""), context=context, assessment=assessment,
                    assessment_revision=revision, source_version=int(fields["source_version"]) if fields.get("source_version") else None,
                    source_digest=fields.get("source_digest") or None, idempotency_key=fields.get("idempotency_key"),
                    entity=fields.get("entity") or None, correlation_id=request_marker,
                )
            except AuthorizationDenied:
                return respond("404 Not Found", b'{"error":"unavailable"}\n', "application/json; charset=utf-8")
            except (JobError, ValueError) as exc:
                code = exc.code if isinstance(exc, JobError) else "invalid_request"
                return respond("422 Unprocessable Entity", json.dumps({"error": code, "request_id": request_marker}).encode(), "application/json; charset=utf-8")
            return respond("202 Accepted" if created else "200 OK", json.dumps({"job": result, "accepted": created}, separators=(",", ":")).encode(), "application/json; charset=utf-8")
        actor = account.role
        user_role = account.role
        jira_admin = (account.role == "product" and account.entities is None and
                      (auth_mode != "oidc" or (membership is not None and membership.role == "product"
                                               and membership.entities is None)))
        restricted = account.entities is not None or actor == "audit"
        visible_histories = {}
        if restricted:
            for row in workflow.records(context=context):
                if account.permits(row["data"]["entity"]):
                    history = [revision for revision in workflow.history(row["assessment"], visible_days=audit_cutoff if actor == "audit" else None, context=context)
                               if account.permits(revision["data"]["entity"])
                               and (actor != "audit" or revision["data"]["compliance"])]
                    if history:
                        visible_histories[row["assessment"]] = history
        access_records = [history[0] for history in visible_histories.values()] if restricted else None
        source_ids = {revision["data"]["source_id"] for history in visible_histories.values() for revision in history}
        if method == "GET" and path == "/logout":
            if auth_mode == "oidc":
                try:
                    identity_verifier.revoke(identity)
                except IdentityError:
                    return respond("503 Service Unavailable", page("Sign out unavailable",
                        "<p>Identity sign-out is temporarily unavailable. Try again later.</p>", show_logout=False))
                return respond("401 Unauthorized", page("Signed out",
                    "<p>You have been signed out and this bearer credential has been revoked.</p>"
                    '<p><a href="/">Return to workspace</a></p>', show_logout=False),
                    extra=(("WWW-Authenticate", "Bearer"),))
            # HTTP Basic Auth has no standard logout; return 401 to prompt browser to clear credentials
            return respond("401 Unauthorized", page("Signed out",
                "<p>You have been signed out. <strong>Close this browser tab</strong> "
                "to fully clear your credentials.</p>"
                '<p><a href="/">Return to workspace</a></p>', show_logout=False),
                extra=(("WWW-Authenticate", 'Basic realm="Circular workspace"'),))

        if path == "/settings/memberships":
            if auth_mode != "oidc" or membership is None or not membership.is_workspace_admin:
                return respond("404 Not Found")
            if method == "GET":
                return respond("200 OK", page("Workspace Settings", workspace.membership_settings(
                    memberships.list_current(), csrf, audit_events=memberships.audit_events()), role=user_role))
            if method == "POST":
                try:
                    fields = urlencoded(env, 12000)
                except ValueError:
                    return respond("400 Bad Request")
                if not compare_digest(fields.get("token", "").encode(), csrf.encode()):
                    return respond("403 Forbidden")
                actor_ref = identity.identity_reference
                action = fields.get("action", "")
                try:
                    if action == "add":
                        target_ref, issuer = memberships.normalize_identity(fields.get("identity", ""), fields.get("issuer", ""))
                        if issuer != identity_verifier.config.issuer:
                            raise MembershipError
                        role = fields.get("role", "")
                        entities = fields.get("entities", "") or None
                        if target_ref == actor_ref and role != membership.role:
                            raise MembershipError
                        result = memberships.add(target_ref, issuer, role, entities, actor_ref, fields.get("reason", ""), request_marker)
                    elif action == "update":
                        if not re.fullmatch(r"[1-9][0-9]{0,18}", fields.get("membership_id", "")):
                            raise MembershipError
                        target_id = int(fields["membership_id"])
                        current = next((item for item in memberships.list_current() if item.id == target_id), None)
                        if current is None:
                            raise MembershipError
                        entities = fields.get("entities", "") or None
                        if current.identity_ref == actor_ref and (fields.get("role", "") != current.role or entities is None and current.entities is not None):
                            raise MembershipError
                        result = memberships.update(target_id, fields.get("role", ""), entities, actor_ref, fields.get("reason", ""), request_marker)
                    elif action in {"deactivate", "reactivate"}:
                        if not re.fullmatch(r"[1-9][0-9]{0,18}", fields.get("membership_id", "")):
                            raise MembershipError
                        target_id = int(fields["membership_id"])
                        current = next((item for item in memberships.list_current() if item.id == target_id), None)
                        if current is None:
                            raise MembershipError
                        if action == "deactivate":
                            result = memberships.deactivate(target_id, actor_ref, fields.get("reason", ""), request_marker)
                        else:
                            result = memberships.reactivate(target_id, actor_ref, fields.get("reason", ""), request_marker)
                    else:
                        raise MembershipError
                except MembershipError:
                    emit(logger, "membership.completed", identity_ref=actor_ref, action=action, outcome="denied",
                         request_id=request_marker, timestamp=utc_timestamp())
                    return respond("403 Forbidden", page("Workspace Settings", "<p>Membership change could not be applied.</p>", role=user_role))
                emit(logger, "membership.completed", identity_ref=actor_ref, action=action, membership_id=result.id,
                     outcome="updated",
                     request_id=request_marker, timestamp=utc_timestamp())
                return respond("303 See Other", extra=(("Location", "/settings/memberships"),))

        if path == "/settings/jira":
            if not jira_admin:
                return respond("404 Not Found")
            integration = JiraIntegrationService(store)
            if method == "GET":
                try:
                    return respond("200 OK", page("Jira Sandbox Settings", workspace.jira_settings(
                        integration.current(context=context), integration.audit_history(context=context), csrf,
                        mapping=JiraMappingService(store).current_mapping(context=context)), role=user_role))
                except AuthorizationDenied:
                    return respond("404 Not Found")
            if method == "POST":
                try:
                    fields = urlencoded(env, 12000)
                except ValueError:
                    return respond("400 Bad Request")
                if not compare_digest(fields.get("token", "").encode(), csrf.encode()):
                    return respond("403 Forbidden")
                action = fields.get("action", "")
                try:
                    if action == "save":
                        result = integration.save(fields.get("site", ""), fields.get("project_key", ""),
                                                  fields.get("issue_type", ""), fields.get("secret_reference", ""),
                                                  context=context, request_id=request_marker)
                    elif action == "save_mapping":
                        try:
                            mapping = json.loads(fields.get("mapping", "{}"))
                        except (TypeError, ValueError, UnicodeError) as exc:
                            raise JiraIntegrationError("invalid_mapping", "The Jira field mapping must be valid JSON.") from exc
                        result = JiraMappingService(store).save_mapping(
                            mapping, context=context, request_id=request_marker)
                    elif action == "validate":
                        result = integration.validate(context=context, request_id=request_marker)
                    elif action == "enable":
                        result = integration.enable(context=context, request_id=request_marker)
                    elif action == "disable":
                        result = integration.disable(context=context, request_id=request_marker)
                    else:
                        raise JiraIntegrationError("invalid_request", "The requested Jira settings action is invalid.")
                except JiraIntegrationError as exc:
                    emit(logger, "jira.integration", action=action, outcome="failed", failure_code=exc.code,
                         request_id=request_marker)
                    try:
                        body = page("Jira Sandbox Settings", workspace.jira_settings(
                            integration.current(context=context), integration.audit_history(context=context), csrf, str(exc),
                            mapping=JiraMappingService(store).current_mapping(context=context)), role=user_role)
                    except AuthorizationDenied:
                        return respond("404 Not Found")
                    return respond("422 Unprocessable Entity", body)
                except AuthorizationDenied:
                    return respond("404 Not Found")
                emit(logger, "jira.integration", action=action, outcome="succeeded",
                     integration_revision=result.get("revision") if action != "save_mapping" else None,
                     mapping_revision=result.get("revision") if action == "save_mapping" else None,
                     validation_state=result.get("validation_state"), request_id=request_marker)
                return respond("303 See Other", extra=(("Location", "/settings/jira"),))

        snapshot_match = re.fullmatch(r"/jira-previews/(jprev_[a-f0-9]{32})", path)
        if method == "GET" and snapshot_match:
            try:
                result = JiraMappingService(store).snapshot(snapshot_match[1], context=context)
            except (AuthorizationDenied, JiraIntegrationError):
                return respond("404 Not Found")
            return respond("200 OK", page("Jira mapping snapshot",
                f'<p>Snapshot <code>{escape(result["snapshot_id"])}</code> · '
                f'{"stale" if result.get("stale") else "current"}</p>'
                f'<pre>{escape(json.dumps(result, indent=2, sort_keys=True))}</pre>', role=user_role))

        if restricted and path == "/":
            return respond("303 See Other", extra=(("Location", "/assessments"),))
        if method == "GET" and path == "/":
            return respond("200 OK", register(store, csrf, context=context, role=actor, jira_settings_access=jira_admin))
        if path == "/assessments" and method == "GET":
            try:
                filters = workspace.values(parse_qs(env.get("QUERY_STRING", ""), max_num_fields=10))
            except ValueError:
                return respond("400 Bad Request", page("Invalid filters", '<a href="/assessments">Reset filters</a>'))
            return respond("200 OK", page("Assessments", workspace.register(workflow, [source for source in store.list(context=context) if not restricted or source["id"] in source_ids],
                                                          actor, csrf, filters,
                                                          records=access_records, catalog=catalog if not restricted else None,
                                                          membership_settings=auth_mode == "oidc" and membership is not None and membership.is_workspace_admin,
                                                          jira_settings_access=jira_admin,
                                                          context=context), role=user_role))
        if path == "/pilot/release-checklist":
            if restricted:
                return respond("404 Not Found")
            manifest_id = version = security_manifest_id = security_version = recovery_performance_id = None
            if method == "GET":
                try:
                    filters = workspace.values(parse_qs(env.get("QUERY_STRING", ""), max_num_fields=6))
                    manifest_id = filters.get("manifest_id") or None
                    version = int(filters["version"]) if filters.get("version") else None
                    security_manifest_id = filters.get("security_manifest_id") or None
                    security_version = int(filters["security_version"]) if filters.get("security_version") else None
                    recovery_performance_id = filters.get("recovery_performance_id") or None
                    checklist = scenarios.checklist(
                        manifest_id=manifest_id, version=version, context=context, security=security,
                        security_manifest_id=security_manifest_id, security_version=security_version,
                        recovery_performance=recovery_performance, recovery_performance_id=recovery_performance_id,
                    )
                    decision_id = filters.get("decision_id") or None
                    decision = pilot_release.get(decision_id, context=context) if decision_id else pilot_release.latest(context=context)
                except (ValueError, ScenarioError, AuthorizationDenied, RecoveryPerformanceError, PilotReleaseError):
                    return respond("404 Not Found")
                checklist["release_decision"] = decision
                if filters.get("format") == "json" or "application/json" in env.get("HTTP_ACCEPT", ""):
                    return respond("200 OK", json.dumps(checklist, ensure_ascii=False, sort_keys=True).encode(),
                                   "application/json; charset=utf-8")
                return respond("200 OK", page("Pilot release checklist",
                    workspace.release_checklist_page(
                        scenarios, actor, csrf, context=context, security=security,
                        recovery_performance=recovery_performance,
                        manifest_id=manifest_id, version=version,
                        security_manifest_id=security_manifest_id, security_version=security_version,
                        recovery_performance_id=recovery_performance_id, pilot_release=pilot_release,
                        decision_id=(decision or {}).get("decision_id"),
                    ), role=user_role))
            if method == "POST":
                if actor not in {"compliance", "product", "operations"}:
                    return respond("403 Forbidden")
                try:
                    fields = urlencoded(env, 300000)
                    if not compare_digest(fields.get("token", "").encode(), csrf.encode()):
                        raise PermissionError
                    release_action = fields.get("release_action")
                    if release_action:
                        if release_action == "prepare":
                            release_checklist = json.loads(fields.get("release_checklist", "{}"))
                            if not isinstance(release_checklist, dict):
                                raise PilotReleaseError("The checklist snapshot is invalid.", "checklist_invalid")
                            if not release_checklist.get("integration") and fields.get("integration_evidence"):
                                release_checklist["integration"] = json.loads(fields["integration_evidence"])
                            if not release_checklist.get("audit") and fields.get("audit_evidence"):
                                release_checklist["audit"] = json.loads(fields["audit_evidence"])
                            result = pilot_release.prepare(
                                release_checklist,
                                json.loads(fields.get("release_scope", "{}")),
                                json.loads(fields.get("release_evidence", "[]")),
                                risks=json.loads(fields.get("release_risks", "[]")),
                                rollback_criteria=fields.get("rollback_criteria") or json.loads(fields.get("release_rollback_criteria", "null")),
                                actor=actor, context=context,
                                exceptions=json.loads(fields.get("release_exceptions", "[]")),
                                request_id=request_marker, correlation_id=request_marker,
                            )
                        elif release_action == "attest":
                            result = pilot_release.attest(
                                fields.get("decision_id"), fields.get("attestation_role") or actor,
                                fields.get("rationale"), context=context, request_id=request_marker,
                                correlation_id=request_marker,
                            )
                        elif release_action == "approve":
                            current_checklist = json.loads(fields["release_checklist"]) if fields.get("release_checklist") else None
                            result = pilot_release.approve(
                                fields.get("decision_id"), checklist=current_checklist, context=context,
                                expected_revision=int(fields["expected_revision"]) if fields.get("expected_revision") else None,
                                request_id=request_marker, correlation_id=request_marker,
                            )
                        elif release_action == "exception":
                            result = pilot_release.record_exception(
                                fields.get("decision_id"), json.loads(fields.get("exception", "{}")),
                                context=context, request_id=request_marker,
                            )
                        elif release_action in {"reject", "rollback", "withdraw"}:
                            result = pilot_release.transition(
                                fields.get("decision_id"), release_action, fields.get("rationale"),
                                context=context,
                                expected_revision=int(fields["expected_revision"]) if fields.get("expected_revision") else None,
                                environment=fields.get("environment") or "staging",
                                external_write_stop=fields.get("external_write_stop") == "true",
                                recovery_evidence=json.loads(fields["recovery_evidence"]) if fields.get("recovery_evidence") else None,
                                request_id=request_marker, correlation_id=request_marker,
                            )
                        else:
                            raise PilotReleaseError("The release action is invalid.", "invalid_transition")
                        if fields.get("format") == "json" or "application/json" in env.get("HTTP_ACCEPT", ""):
                            return respond("200 OK", json.dumps(result, ensure_ascii=False, sort_keys=True).encode(),
                                           "application/json; charset=utf-8")
                        return respond("303 See Other", extra=(("Location", "/pilot/release-checklist"),))
                    if fields.get("recovery_performance"):
                        evidence = json.loads(fields.get("recovery_performance", ""))
                        if not isinstance(evidence, dict):
                            raise RecoveryPerformanceError("Recovery/performance evidence must be an object.")
                        recovery_result = recovery_performance.run(
                            recovery=evidence.get("recovery"), performance=evidence.get("performance"),
                            actor=actor, context=context, request_id=request_marker,
                        )
                        checklist = recovery_result
                    elif fields.get("security_manifest"):
                        manifest = json.loads(fields.get("security_manifest", ""))
                        results = json.loads(fields.get("security_results", "[]")) if fields.get("security_results") else []
                        provider_evidence = json.loads(fields.get("provider_evidence", "null")) if fields.get("provider_evidence") else None
                        checklist = security.run(manifest, actor, context=context, results=results,
                                                 provider_evidence=provider_evidence, request_id=request_marker)
                    else:
                        manifest = json.loads(fields.get("manifest", ""))
                        checklist = scenarios.run(manifest, actor, context=context, request_id=request_marker)
                except PermissionError:
                    return respond("403 Forbidden")
                except (ValueError, ScenarioError, IntakeError, AuthorizationDenied, RecoveryPerformanceError, PilotReleaseError) as exc:
                    emit(logger, "scenario.validation", request_id=request_marker, outcome="failed",
                         failure_code=getattr(exc, "code", "scenario_invalid"))
                    return respond("422 Unprocessable Entity", page("Pilot release checklist",
                        workspace.release_checklist_page(
                            scenarios, actor, csrf, str(exc), context=context, security=security,
                            recovery_performance=recovery_performance,
                            manifest_id=manifest_id, version=version,
                            security_manifest_id=security_manifest_id, security_version=security_version,
                            recovery_performance_id=recovery_performance_id, pilot_release=pilot_release,
                        ), role=user_role))
                if "control_count" in checklist:
                    emit(logger, "security.acceptance", request_id=request_marker, security_status=checklist["status"],
                         security_control_count=checklist["control_count"], security_passed_count=checklist["passed"],
                         security_failed_count=checklist["failed"], security_incomplete_count=checklist["incomplete"],
                         security_provider_count=checklist["provider_count"], security_local_count=checklist["local_count"])
                elif "acceptance_id" in checklist:
                    recovery_evidence = checklist["recovery"]
                    performance_evidence = checklist["performance"]
                    emit(logger, "recovery.performance.acceptance", request_id=request_marker,
                         acceptance_status=checklist["status"],
                         recovery_evidence_source=checklist["evidence_source"]["recovery"],
                         performance_evidence_source=checklist["evidence_source"]["performance"],
                         acceptance_correlation_id=checklist["correlation_id"],
                         rpo_seconds=recovery_evidence.get("rpo_seconds"),
                         rto_seconds=recovery_evidence.get("rto_seconds"),
                         draft_p95_seconds=performance_evidence["draft_time"].get("p95_seconds"),
                         cohort_size=performance_evidence["draft_time"].get("cohort_size"),
                         retry_rate=performance_evidence["retries"].get("percent"),
                         manual_review_rate=performance_evidence["manual_review"].get("percent"),
                         owner=checklist["owner"], remediation=checklist["remediation"])
                else:
                    emit(logger, "scenario.validation", request_id=request_marker, outcome=checklist["status"],
                         scenario_count=checklist["scenario_count"], succeeded_count=checklist["passed"],
                         blocked_count=checklist["blocked"], incomplete_count=checklist["incomplete"],
                         failed_count=checklist["failed"], unsupported_approved=checklist["unsupported_approved"],
                         unsupported_exported=checklist["unsupported_exported"])
                return respond("303 See Other", extra=(("Location", "/pilot/release-checklist"),))
        if path in {"/catalog", "/catalog/profile", "/catalog/baseline", "/catalog/baseline_pdf", "/pilot"}:
            if restricted:
                return respond("404 Not Found")
            is_pilot = path == "/pilot"
            def render(service, role, csrf_token, error=""):
                if is_pilot:
                    return workspace.pilot_page(service, role, csrf_token, error, workflow.activity_metrics(context=context), context=context)
                return workspace.settings(service, role, csrf_token, error, context=context)
            service = pilot if is_pilot else catalog
            heading = "Pilot scorecard" if is_pilot else "Profiles and baselines"
            if method == "GET" and path in {"/catalog", "/pilot"}:
                return respond("200 OK", page(heading, render(service, actor, csrf), role=user_role))
            if method == "POST" and path != "/catalog":
                try:
                    if path == "/catalog/baseline_pdf":
                        if actor not in {"analyst", "product"}:
                            raise PermissionError
                        parts = multipart_fields(env, csrf, {
                            "token", "pdf", "record_id", "expected", "name", "product", "owner", "features",
                        })
                        _, raw = pdf_attachment(parts["pdf"])
                        fields = {key: multipart_text(part) for key, part in parts.items() if key not in {"pdf", "token"}}
                        fields.update(document=raw, format="pdf")
                    else:
                        fields = urlencoded(env, 300000)
                        if not compare_digest(fields.get("token", "").encode(), csrf.encode()):
                            raise PermissionError
                    if is_pilot:
                        pilot.record(fields, actor, identity=account.name, context=context)
                    else:
                        kind = "profile" if path.endswith("/profile") else "baseline"
                        catalog.save(kind, fields, actor, int(fields["record_id"]) if fields.get("record_id") else None,
                                     int(fields["expected"]) if fields.get("expected") else None,
                                     identity=account.name, context=context)
                except PermissionError:
                    return respond("403 Forbidden")
                except (IntakeError, ValueError) as exc:
                    return respond("422 Unprocessable Entity", page(heading, render(service, actor, csrf, str(exc)), role=user_role))
                return respond("303 See Other", extra=(("Location", "/pilot" if is_pilot else "/catalog"),))
        assessment = re.fullmatch(r"/assessments/([0-9]{1,18})(?:/([a-z_]+))?", path)
        if assessment and restricted and not any(row["assessment"] == int(assessment[1]) for row in access_records):
            return respond("404 Not Found")
        if assessment and method == "GET" and not assessment[2]:
            assessment_id = int(assessment[1])
            records = visible_histories[assessment_id] if restricted else workflow.history(assessment_id, context=context)
            if records:
                requested = env.get("QUERY_STRING", "").removeprefix("revision=")
                revision = int(requested) if re.fullmatch(r"[0-9]{1,18}", requested) else None
                if revision is not None and not any(record["revision"] == revision for record in records):
                    return respond("404 Not Found")
                return respond("200 OK", page("Assessment", workspace.detail(records, actor, csrf, requested=revision, store=store, context=context), role=user_role))
        if method == "POST" and (path == "/assessments" or assessment and assessment[2]):
            try:
                length = int(env.get("CONTENT_LENGTH") or 0)
                if not 0 < length <= 200000:
                    raise ValueError
                fields = workspace.values(parse_qs(env["wsgi.input"].read(length).decode(),
                                                   keep_blank_values=True, max_num_fields=32))
            except ValueError:
                return respond("400 Bad Request")
            if not compare_digest(fields.get("token", "").encode(), csrf.encode()):
                return respond("403 Forbidden")
            if actor == "audit":
                return respond("403 Forbidden")
            identifier = int(assessment[1]) if assessment else None
            try:
                if identifier is None:
                    if actor != "analyst" or restricted:
                        raise IntakeError("A workspace-wide Analyst must create assessments.")
                    pin_catalog(catalog, fields, context=context)
                    identifier = workflow.create(int(fields.get("source_id", 0)), fields, account.name, context=context)
                else:
                    action = assessment[2]
                    if action == "preview_csv":
                        from .delivery import csv_export, csv_mapping_from_env
                        history = workflow.history(identifier, context=context)
                        if (actor not in {"analyst", "product"} or not history
                                or history[0]["revision"] != int(fields.get("revision", 0))
                                or not history[0]["data"]["product_approval"]):
                            raise IntakeError("Current Product approval is required to preview this CSV.")
                        contents = csv_export(active_stories(history[0]["data"]), csv_mapping_from_env()).decode()
                        return respond("200 OK", page("Jira CSV preview",
                            f'<pre>{escape(contents)}</pre><a href="/assessments/{identifier}">Back</a>', role=user_role))
                    if action == "jira_mapping_preview":
                        if actor != "product":
                            raise IntakeError("Only Product can preview and validate the Jira mapping.")
                        from .delivery import workspace_origin
                        expected = int(fields.get("revision", 0))
                        try:
                            result = workflow.jira_mapping_preview(
                                identifier, expected, origin=workspace_origin(), context=context,
                                request_id=request_marker,
                            )
                        except JiraIntegrationError as exc:
                            emit(logger, "jira.mapping_preview", action="preview", outcome="failed",
                                 failure_code=exc.code, request_id=request_marker)
                            return respond("422 Unprocessable Entity", page(
                                "Jira mapping preview", f"<p>{escape(str(exc))}</p>", role=user_role))
                        emit(logger, "jira.mapping_preview", action="preview", outcome="succeeded",
                             snapshot_id=result.get("snapshot_id"), mapping_revision=result.get("mapping_revision"),
                             assessment_revision=result.get("assessment_revision"),
                             story_count=len(result.get("payload", [])),
                             diagnostic_count=len(result.get("diagnostics", [])),
                             eligible=bool(result.get("eligible") and not result.get("stale")),
                             request_id=request_marker)
                        return respond("200 OK", page("Jira mapping preview",
                            f'<p>Snapshot <code>{escape(result["snapshot_id"])}</code> · '
                             f'{"Eligible for dispatch" if result.get("usable") else "Ineligible or stale"}</p>'
                            f'<pre>{escape(json.dumps(result, indent=2, sort_keys=True))}</pre>'
                            f'<a href="/assessments/{identifier}">Back</a>', role=user_role))
                    if action in {"jira_preview", "jira_create", "jira_batch", "jira_reconcile"}:
                        from .delivery import JiraClient, jira_config_from_env, workspace_origin
                        if action == "jira_reconcile":
                            result = workflow.jira_reconcile(
                                fields.get("intent", ""), context=context, client=None,
                                request_id=request_marker, decision=fields.get("decision") or None,
                                rationale=fields.get("rationale") or None, assessment=identifier,
                            )
                            emit(logger, "jira.reconciliation", action="reconcile", outcome=result.get("resolution"),
                                 intent_id=result.get("intent_id"), attempt_id=result.get("attempt_id"),
                                 failure_code=result.get("evidence_code"), request_id=request_marker)
                            return respond("303 See Other", extra=(
                                ("Location", f"/assessments/{identifier}"),
                            ))
                        config = jira_config_from_env()
                        if not config:
                            raise IntakeError("Direct Jira is disabled. Use approved CSV export.")
                        config = JiraMappingService(store).apply_mapping(config, context=context)
                        origin = workspace_origin()
                        if action in {"jira_create", "jira_batch"} and not origin:
                            raise IntakeError("Set the deployed HTTPS workspace origin before creating Jira issues.")
                        client = JiraClient(config)
                        expected = int(fields.get("revision", 0))
                        if action == "jira_batch":
                            results = workflow.jira_batch(
                                identifier, expected, actor, client, identity=account.name, origin=origin,
                                context=context, snapshot_id=fields.get("snapshot"),
                                idempotency_key=fields.get("idempotency_key") or request_marker,
                                request_id=request_marker,
                            )
                            emit(logger, "jira.dispatch", action="batch", outcome="completed",
                                 preview_snapshot_id=fields.get("snapshot"), story_count=len(results),
                                 succeeded_count=sum(row.get("status") == "succeeded" for row in results.values()),
                                 failed_count=sum(row.get("status") == "failed" for row in results.values()),
                                 uncertain_count=sum(row.get("status") == "uncertain" for row in results.values()),
                                 request_id=request_marker)
                            return respond("200 OK", page("Jira dispatch results",
                                f'<p>Snapshot <code>{escape(fields.get("snapshot", ""))}</code></p>'
                                f'<pre>{escape(json.dumps(results, indent=2, sort_keys=True))}</pre>'
                                f'<a href="/assessments/{identifier}">Back to assessment</a>', role=user_role))
                        result = workflow.jira(identifier, expected, actor, action,
                                               fields.get("story", ""), client, identity=account.name, origin=origin, context=context,
                                               snapshot_id=fields.get("snapshot") if action == "jira_create" else None,
                                               idempotency_key=fields.get("idempotency_key") or request_marker if action == "jira_create" else None,
                                               request_id=request_marker if action == "jira_create" else None)
                        if action == "jira_preview":
                            return respond("200 OK", page("Jira payload preview",
                                f'<pre>{escape(json.dumps(result, indent=2))}</pre><a href="/assessments/{identifier}">Back</a>', role=user_role))
                        if action == "jira_create":
                            emit(logger, "jira.dispatch", action="story", outcome=result.get("status"),
                                 preview_snapshot_id=fields.get("snapshot"), story_count=1,
                                 succeeded_count=int(result.get("status") == "succeeded"),
                                 failed_count=int(result.get("status") == "failed"),
                                 uncertain_count=int(result.get("status") == "uncertain"),
                                 intent_id=result.get("intent_id"), attempt_id=result.get("attempt_id"),
                                 failure_code=result.get("failure_code"), request_id=request_marker)
                        return respond("303 See Other", extra=(("Location", f"/assessments/{identifier}"),))
                    if action == "dependency" and restricted and fields.get("linked_source"):
                        linked_id = fields["linked_source"]
                        if not re.fullmatch(r"[0-9]{1,18}", linked_id) or int(linked_id) not in source_ids:
                            return respond("404 Not Found")
                    if action == "repin" and restricted:
                        return respond("403 Forbidden")
                    if action == "submit":
                        history = workflow.history(identifier, context=context)
                        entity = history[0]["data"]["entity"] if history else ""
                        reviewer = fields.get("reviewer")
                        if auth_mode == "oidc":
                            reviewer_valid = any(candidate.identity_ref == reviewer and candidate.role == "compliance"
                                                 and candidate.active and candidate.permits(entity)
                                                 for candidate in memberships.list_current())
                        else:
                            reviewer_valid = any(candidate.name == reviewer and candidate.role == "compliance"
                                                 and candidate.permits(entity) for candidate in accounts)
                        if not reviewer_valid:
                            raise IntakeError("Assign a Compliance reviewer with access to this entity.")
                    if action == "revise":
                        fields.pop("profile_snapshot", None)
                        fields.pop("baseline_snapshot", None)
                        history = workflow.history(identifier, context=context)
                        if history and not restricted:
                            before = history[0]["data"]
                            for kind in ("profile", "baseline"):
                                if not fields.get(kind) and not fields.get(kind + "_pin"):
                                    fields[kind] = before[kind]
                            fields.setdefault("product", before["product"])
                            pin_catalog(catalog, fields, context=context)
                            if (fields.get("entity", before["entity"]) != before["entity"]
                                    or fields["product"] != before["product"]):
                                raise IntakeError("Create a separate assessment for a different scope.")
                            for kind in ("profile", "baseline"):
                                if not fields.get(kind + "_snapshot") and fields[kind] == before[kind]:
                                    fields[kind + "_snapshot"] = before.get(kind + "_snapshot")
                    data = workflow.mutate(identifier, int(fields.get("revision", 0)), actor, action, fields,
                                           identity=account.name, context=context)
                    if action == "export_report":
                        report = {key: value for key, value in data.items() if key not in {"source_text", "baseline"}}
                        for kind in ("profile_snapshot", "baseline_snapshot"):
                            if snapshot := report.get(kind):
                                report[kind] = {key: snapshot[key] for key in ("id", "version", "digest") if key in snapshot}
                        report["stories"] = active_stories(data) if report["product_approval"] else []
                        report["exported_by"] = account.name
                        report["exported_at"] = data["exports"][-1]["timestamp"]
                        report["assessment"] = identifier
                        report["revision"] = int(fields["revision"])
                        body = json.dumps(report, ensure_ascii=False, indent=2).encode()
                        return respond("200 OK", body, "application/json",
                                       extra=(("Content-Disposition", 'attachment; filename="assessment.json"'),))
                    if action == "export_csv":
                        from .delivery import csv_export
                        export = data["exports"][-1]
                        origin = export["origin"]
                        approved = data["product_approval"]["revision"] if "revision" in data["product_approval"] else fields["revision"]
                        stories = [{**row, "id": f"{identifier}-{row['id']}", "status": "Product approved",
                                    "source_url": origin + row["source_url"],
                                    "gap_id": "\n".join(
                                        f"{origin}/assessments/{identifier}?revision={approved}#gap-{gap_id}"
                                        for gap_id in linked_gap_ids(row)
                                    )}
                                   for row in active_stories(data)]
                        return respond("200 OK", csv_export(stories, export["mapping"]), "text/csv; charset=utf-8",
                                       extra=(("Content-Disposition", 'attachment; filename="stories.csv"'),))
            except (IntakeError, JiraIntegrationError, ValueError) as exc:
                records = workflow.history(identifier, context=context) if identifier else []
                if records:
                    return respond("422 Unprocessable Entity", page("Assessment", workspace.detail(records, actor, csrf, str(exc), store=store, context=context), role=user_role))
                return respond("422 Unprocessable Entity", page("Assessment unavailable",
                               f'<p role="alert">{escape(str(exc))}</p><a href="/assessments">Back to assessments</a>', role=user_role))
            return respond("303 See Other", extra=(("Location", f"/assessments/{identifier}"),))
        if method == "POST" and (path in {"/sources", "/uploads"} or path.endswith("/extract")) and (actor != "analyst" or restricted):
            return respond("403 Forbidden")
        if method == "POST" and path == "/sources":
            try:
                length = int(env.get("CONTENT_LENGTH") or 0)
                if not 0 < length <= 8192:
                    raise ValueError
                data = parse_qs(env["wsgi.input"].read(length).decode("utf-8"), max_num_fields=5)
            except ValueError:
                return respond("400 Bad Request", register(store, csrf, "Invalid import request.", context=context))
            if not compare_digest(data.get("token", [""])[0].encode(), csrf.encode()):
                return respond("403 Forbidden", page("Import unavailable", "<p>Reload the register and try again.</p>", role=user_role))
            try:
                url = data.get("url", [""])[0].strip()
                issuer = publisher(url)
                final_url, media, raw = retrieve(url)
                source_id, created = store.save(url, final_url, issuer, media, raw, context=context)
            except ArtifactError:
                return respond("503 Service Unavailable", register(store, csrf, "Document storage is temporarily unavailable.", url, context=context))
            except PublisherRefused as exc:
                return respond("422 Unprocessable Entity",
                               register(store, csrf, str(exc), url, store.saved_sources_for_url(url, context=context), context=context))
            except IntakeError as exc:
                return respond("422 Unprocessable Entity", register(store, csrf, str(exc), url, context=context))
            suffix = "" if created else "?duplicate=1"
            return respond("303 See Other", extra=(("Location", f"/sources/{source_id}{suffix}"),))
        if method == "POST" and path == "/uploads":
            try:
                filename, raw, supplied_url = uploaded_pdf(env, csrf)
                source_id, created = store.save(
                    filename, f"upload:{filename}", "Customer supplied", "application/pdf", raw, context=context
                )
                if supplied_url:
                    store.link_supplied_url(source_id, supplied_url, context=context)
            except PermissionError:
                return respond("403 Forbidden", page("Upload unavailable", "<p>Reload the register and try again.</p>", role=user_role))
            except ArtifactError:
                return respond("503 Service Unavailable", register(store, csrf, "Document storage is temporarily unavailable.", context=context))
            except IntakeError as exc:
                return respond("422 Unprocessable Entity", register(store, csrf, str(exc), context=context))
            suffix = "" if created else "?duplicate=1"
            return respond("303 See Other", extra=(("Location", f"/sources/{source_id}{suffix}"),))
        extract_match = re.fullmatch(r"/sources/([0-9]{1,18})/extract", path)
        if method == "POST" and extract_match:
            try:
                length = int(env.get("CONTENT_LENGTH") or 0)
                if not 0 < length <= 256:
                    raise ValueError
                data = parse_qs(env["wsgi.input"].read(length).decode("utf-8"), max_num_fields=1)
            except ValueError:
                return respond("400 Bad Request")
            if not compare_digest(data.get("token", [""])[0].encode(), csrf.encode()):
                return respond("403 Forbidden")
            source_id = int(extract_match[1])
            try:
                if store.extract_pdf(source_id, context=context):
                    return respond("303 See Other", extra=(("Location", f"/sources/{source_id}"),))
            except IntakeError as exc:
                return respond("422 Unprocessable Entity", details(store.get(source_id, context=context), False, csrf, str(exc), store.supplied_urls(source_id, context=context)))
            except ArtifactError:
                return respond("503 Service Unavailable", details(store.get(source_id, context=context), False, csrf, "Document storage is temporarily unavailable.", store.supplied_urls(source_id, context=context)))
        match = re.fullmatch(r"/sources/([0-9]{1,18})(/original|/preview)?", path)
        if method == "GET" and match:
            if restricted and int(match[1]) not in source_ids:
                return respond("404 Not Found")
            source = store.get(int(match[1]), context=context)
            if source:
                with closing(store.connect()) as db:
                    artifact_row = db.execute(
                        "SELECT * FROM artifact WHERE source_id = ? AND artifact_type = 'source-original' ORDER BY id DESC LIMIT 1",
                        (source["id"],),
                    ).fetchone()
                if artifact_row:
                    try:
                        artifact = record_from_row(artifact_row)
                        original = read_artifact(store.artifact_store, artifact, ArtifactScope(store.workspace_key, "source-original", source_id=source["id"]), context=context)
                    except ArtifactError:
                        return respond("503 Service Unavailable")
                else:
                    return respond("503 Service Unavailable")
                if match[2] == "/preview":
                    if source["content_type"] != "application/pdf":
                        return respond("404 Not Found")
                    return respond("200 OK", original, "application/pdf",
                                   extra=(("Content-Disposition", "inline"),), inline_pdf=True)
                if match[2] == "/original":
                    extension = "pdf" if source["content_type"] == "application/pdf" else "html"
                    return respond("200 OK", original, "application/octet-stream",
                                   extra=(("Content-Disposition", f'attachment; filename="source-{source["id"]}.{extension}"'),))
                return respond("200 OK", details(source, env.get("QUERY_STRING") == "duplicate=1", csrf,
                                                 supplied_urls=store.supplied_urls(source["id"], context=context)))
        return respond("404 Not Found", page("Page unavailable", "<p>Open a publication from the register.</p>", role=user_role))

    def app(env, start):
        marker = request_id(env.get("HTTP_X_REQUEST_ID"))
        env["circular.request_id"] = marker
        try:
            return handle(env, start)
        except AuthorizationDenied as error:
            emit(logger, "authorization.denied", **denial_evidence(error, marker))
            body = b"Page unavailable.\n"
            start("404 Not Found", [
                ("Content-Type", "text/plain; charset=utf-8"),
                ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"), ("X-Request-ID", marker),
                ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
            ])
            return [body]
        except Exception:
            method, path = env.get("REQUEST_METHOD", ""), env.get("PATH_INFO", "")
            start("500 Internal Server Error", [
                ("Content-Type", "text/plain; charset=utf-8"),
                ("Content-Length", "23"), ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"), ("X-Request-ID", marker),
                ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
            ])
            if logger:
                emit_request(logger, marker, method, path, 500, "internal_error",
                             0)
            return [b"Internal server error.\n"]

    return app


def main():
    parser = argparse.ArgumentParser(description="Run the local Circular Impact Analyzer workspace.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".rbi-circular-impact-analyzer")
    parser.add_argument("--accounts", type=Path, help="JSON file of named workspace accounts and entity grants")
    args = parser.parse_args()
    try:
        accounts = configured_accounts(args.accounts) if args.accounts else None
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    args.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = args.data_dir / "workspace.sqlite3"
    db.touch(mode=0o600, exist_ok=True)
    password = token_urlsafe(18)
    reviewers = {role: token_urlsafe(18) for role in ("compliance", "product", "operations")}
    with make_server("127.0.0.1", args.port, application(Store(db), password, reviewer_passwords=reviewers, named_accounts=accounts)) as server:
        print("WARNING: wsgiref is a development server; use circular_app.wsgi:app behind a supported WSGI server in production.", flush=True)
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        if accounts is None:
            print(f"user analyst, password {password}", flush=True)
            for role, secret in reviewers.items():
                print(f"user {role}, password {secret}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
