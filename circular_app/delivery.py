"""CSV export and gated Jira Cloud transport for approved delivery work."""
import base64
import csv
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
from io import StringIO
import json
import math
import os
import re
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from contextlib import closing

from .sources import NoRedirect, PublisherHTTPSHandler
from .secrets import ManagedSecretError, SECRET_VERSION, required_value, require_contract


class DeliveryError(ValueError):
    """Delivery input or configuration is invalid."""


CSV_FIELDS = {
    "id": "Story ID",
    "title": "Summary",
    "description": "Description",
    "acceptance_criteria": "Acceptance Criteria",
    "source_url": "Source",
    "gap_id": "Gap",
    "owner": "Owner",
    "due_date": "Due Date",
    "status": "Status",
}
MARKER = re.compile(r"rbi-[0-9a-f]{32}")
ISSUE_KEY = re.compile(r"[A-Z][A-Z0-9_]+-[1-9][0-9]*")
PROJECT_KEY = re.compile(r"[A-Z][A-Z0-9_]{1,29}")
PROVIDER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net")
CUSTOM_FIELD = re.compile(r"customfield_[0-9]+")
SECRET_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
ISSUE_TYPE_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:/-]{0,127}\Z")
SAFE_RECONCILIATION_CODE = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")
REJECTED_CREATE = {400, 401, 403, 404, 405, 413, 415, 422}
JIRA_MAPPING_FIELDS = frozenset(CSV_FIELDS) | {"scope", "links"}


class _SafeMarkupParser(HTMLParser):
    """Convert markup into plain text without retaining executable markup."""

    BLOCK_TAGS = frozenset({"address", "article", "blockquote", "br", "div", "dl", "dt", "dd",
                            "h1", "h2", "h3", "h4", "h5", "h6", "li", "ol", "p", "pre", "section",
                            "table", "tr", "ul"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag.casefold() in self.BLOCK_TAGS and self.parts and not self.parts[-1].endswith("\n"):
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag.casefold() in self.BLOCK_TAGS and self.parts and not self.parts[-1].endswith("\n"):
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def _markup_text(value):
    raw = cell_text(value)
    if not re.search(r"<\/?[A-Za-z][^>]*>", raw):
        return raw
    parser = _SafeMarkupParser()
    try:
        parser.feed(raw)
        parser.close()
    except (TypeError, ValueError):
        # Malformed markup is represented as text after removing tag-shaped
        # syntax; it must never cross the provider boundary as HTML.
        return re.sub(r"<[^>]*>", "", raw)
    return "".join(parser.parts)


def safe_text(value):
    """Normalize a value for CSV/Jira while retaining multiline content safely."""
    raw = _markup_text(value)
    visible = re.sub(r"^[\s\ufeff]+", "", raw)
    if raw.startswith(("\t", "\r", "\n")) or visible.startswith(("=", "+", "-", "@")):
        return "'" + raw
    return raw


def cell_text(value):
    if value is None:
        return ""
    if isinstance(value, (tuple, list)):
        return "\n".join(str(line) for line in value)
    return str(value)


def safe_cell(value):
    return safe_text(value)


def csv_export(stories, mapping=None):
    """Build a UTF-8 CSV that preserves multiline values and neutralizes formulas."""
    headings = CSV_FIELDS if mapping is None else mapping
    if not isinstance(headings, dict) or not headings or any(
        field not in CSV_FIELDS or not isinstance(label, str) or not label.strip()
        for field, label in headings.items()
    ):
        raise DeliveryError("CSV mapping must map supported story fields to nonempty column names.")
    if len({name.strip().casefold() for name in headings.values()}) != len(headings):
        raise DeliveryError("CSV column names must be unique.")
    if mapping is not None and not {"id", "title", "acceptance_criteria", "source_url", "gap_id", "status"} <= headings.keys():
        raise DeliveryError("CSV mapping requires story ID, summary, acceptance criteria, source, gap and status.")
    result = StringIO(newline="")
    writer = csv.writer(result)
    writer.writerow([safe_cell(heading) for heading in headings.values()])
    for story in stories:
        writer.writerow([safe_cell(story.get(key)) for key in headings])
    return result.getvalue().encode("utf-8")



def csv_mapping_from_env(env=None):
    env = os.environ if env is None else env
    raw = env.get("RBI_CSV_MAPPING", "")
    if not raw:
        return None
    try:
        mapping = json.loads(raw)
    except ValueError as exc:
        raise DeliveryError("RBI_CSV_MAPPING must be a JSON object.") from exc
    csv_export([], mapping)
    return mapping


def workspace_origin(env=None):
    env = os.environ if env is None else env
    value = env.get("RBI_WORKSPACE_URL", "").rstrip("/")
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.path or parsed.query or parsed.fragment or parsed.port not in {None, 443}
                or not re.fullmatch(r"[a-zA-Z0-9.-]+", parsed.hostname)):
            raise ValueError
    except ValueError as exc:
        raise DeliveryError("RBI_WORKSPACE_URL must be the HTTPS workspace origin.") from exc
    return value


def jira_site(value):
    """Normalize one HTTPS Atlassian Cloud site without accepting credentials or paths."""
    if not isinstance(value, str):
        raise DeliveryError("Jira site must be an HTTPS Atlassian Cloud site.")
    value = value.strip().rstrip("/")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise DeliveryError("Jira site must be an HTTPS Atlassian Cloud site.") from exc
    if (parsed.scheme != "https" or not parsed.hostname or not HOST.fullmatch(parsed.hostname)
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
            or port not in {None, 443}):
        raise DeliveryError("Jira site must be an HTTPS Atlassian Cloud site.")
    return "https://" + parsed.hostname.lower()


def jira_sandbox_allowlist(env=None):
    """Read the explicit, environment-owned HTTPS Atlassian sandbox allowlist."""
    env = os.environ if env is None else env
    raw = env.get("RBI_JIRA_SANDBOX_ALLOWLIST", "")
    if isinstance(raw, str) and raw.strip().startswith("["):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError, UnicodeError) as exc:
            raise DeliveryError("RBI_JIRA_SANDBOX_ALLOWLIST is invalid.") from exc
    if isinstance(raw, str):
        values = [item.strip() for item in raw.split(",") if item.strip()]
    elif isinstance(raw, (list, tuple, set, frozenset)):
        values = list(raw)
    else:
        raise DeliveryError("RBI_JIRA_SANDBOX_ALLOWLIST is invalid.")
    if not values:
        raise DeliveryError("Jira sandbox allowlist is required.")
    try:
        return frozenset(jira_site(value) for value in values)
    except DeliveryError as exc:
        raise DeliveryError("RBI_JIRA_SANDBOX_ALLOWLIST is invalid.") from exc


def validate_secret_reference(value):
    if not isinstance(value, str) or not SECRET_REFERENCE.fullmatch(value.strip()):
        raise DeliveryError("Jira secret reference is invalid.")
    return value.strip()


def _safe_identifier(value, name, pattern=PROJECT_KEY):
    if not isinstance(value, str) or not pattern.fullmatch(value.strip()):
        raise DeliveryError(f"Jira {name} is invalid.")
    return value.strip()


def jira_config_from_provider(site, project, issue_type, secret_reference, env=None):
    """Resolve provider-injected Jira credentials without returning or persisting the secret value."""
    env = os.environ if env is None else env
    if env.get("RBI_ENVIRONMENT") in {"staging", "production"}:
        try:
            require_contract(env)
        except ManagedSecretError as exc:
            raise DeliveryError("Managed Jira secret contract is invalid.") from exc
    site = jira_site(site)
    project = _safe_identifier(project, "project key")
    issue_type = _safe_identifier(issue_type, "issue type", ISSUE_TYPE_REFERENCE)
    secret_reference = validate_secret_reference(secret_reference)
    injected_reference = env.get("RBI_JIRA_SECRET_REFERENCE", env.get("RBI_JIRA_SECRET_REF", ""))
    if not isinstance(injected_reference, str) or injected_reference.strip() != secret_reference:
        raise DeliveryError("Jira provider secret reference is unavailable.")
    managed_credentials = env.get("RBI_JIRA_CREDENTIALS_JSON")
    if not managed_credentials:
        raise DeliveryError("Managed Jira credentials are unavailable.")
    try:
        credentials = json.loads(managed_credentials)
    except (TypeError, ValueError, UnicodeError) as exc:
        raise DeliveryError("Managed Jira credentials are invalid.") from exc
    if (not isinstance(credentials, dict) or not isinstance(credentials.get("email"), str)
            or not isinstance(credentials.get("api_token"), str)):
        raise DeliveryError("Managed Jira credentials are invalid.")
    try:
        version = required_value(env, "RBI_JIRA_CREDENTIAL_VERSION").value.strip()
    except ManagedSecretError as exc:
        raise DeliveryError("Managed Jira credential version is unavailable.") from exc
    if not SECRET_VERSION.fullmatch(version):
        raise DeliveryError("Managed Jira credential version is invalid.")
    return JiraConfig(site, credentials["email"], credentials["api_token"], project, issue_type,
                      credential_version=version)


def correlation_marker(workspace, project, story_id):
    material = json.dumps([str(workspace), str(project), str(story_id)], ensure_ascii=True)
    return "rbi-" + sha256(material.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class JiraConfig:
    base_url: str
    email: str
    api_token: str = field(repr=False)
    project: str
    issue_type: str
    required_fields: tuple[str, ...] = ("summary", "description", "project", "issuetype", "labels")
    field_mapping: tuple[tuple[str, str], ...] = ()
    credential_version: str | None = field(default=None, repr=False)
    project_id: str | None = None
    issue_type_id: str | None = None

    def __post_init__(self):
        try:
            parts = urlsplit(self.base_url)
        except ValueError as exc:
            raise DeliveryError("Jira base URL must be an HTTPS Atlassian Cloud site.") from exc
        if (not self.base_url.startswith("https://") or parts.scheme != "https"
                or not HOST.fullmatch(parts.netloc)
                or parts.path not in {"", "/"} or parts.query or parts.fragment):
            raise DeliveryError("Jira base URL must be an HTTPS Atlassian Cloud site.")
        if not PROJECT_KEY.fullmatch(self.project) or not self.issue_type.strip():
            raise DeliveryError("A Jira project key and issue type are required.")
        if (not self.email.strip() or not self.api_token.strip()
                or ":" in self.email or any(ord(char) < 32 for char in self.email + self.api_token)):
            raise DeliveryError("Valid server-side Jira credentials are required.")
        if self.credential_version is not None and (
                not isinstance(self.credential_version, str)
                or not SECRET_VERSION.fullmatch(self.credential_version.strip())):
            raise DeliveryError("Jira credential version is invalid.")
        for value, label in ((self.project_id, "project ID"), (self.issue_type_id, "issue type ID")):
            if value is not None and (not isinstance(value, str) or not PROVIDER_ID.fullmatch(value)):
                raise DeliveryError(f"Jira {label} is invalid.")
        mapping = dict(self.field_mapping)
        if len(mapping) != len(self.field_mapping):
            raise DeliveryError("Jira custom field mappings must use unique field IDs.")
        if any(not isinstance(field, str) or not isinstance(source, str)
               or not CUSTOM_FIELD.fullmatch(field) or source not in JIRA_MAPPING_FIELDS
               for field, source in mapping.items()):
            raise DeliveryError("Jira custom field mappings must use customfield IDs and supported story fields.")
        object.__setattr__(self, "field_mapping", tuple(mapping.items()))
        object.__setattr__(self, "base_url", self.base_url.rstrip("/"))


def jira_config_from_env(env=None):
    env = os.environ if env is None else env
    if env.get("RBI_JIRA_ENABLED") != "1":
        return None
    if env.get("RBI_ENVIRONMENT") == "staging":
        raise DeliveryError("Jira is disabled in staging.")
    if env.get("RBI_ENVIRONMENT") == "production":
        try:
            require_contract(env)
        except ManagedSecretError as exc:
            raise DeliveryError("Managed Jira secret contract is invalid.") from exc
    credentials = {}
    managed_credentials = env.get("RBI_JIRA_CREDENTIALS_JSON")
    if managed_credentials:
        try:
            credentials = json.loads(managed_credentials)
        except (TypeError, ValueError, UnicodeError) as exc:
            raise DeliveryError("Managed Jira credentials are invalid.") from exc
        if (not isinstance(credentials, dict) or
                not isinstance(credentials.get("email"), str) or
                not isinstance(credentials.get("api_token"), str)):
            raise DeliveryError("Managed Jira credentials are invalid.")
    elif env.get("RBI_ENVIRONMENT") in {"staging", "production"}:
        raise DeliveryError("Managed Jira credentials are required.")
    else:
        credentials = {
            "email": env.get("RBI_JIRA_EMAIL", ""),
            "api_token": env.get("RBI_JIRA_API_TOKEN", ""),
        }
    try:
        credential_version = required_value(env, "RBI_JIRA_CREDENTIAL_VERSION").value if managed_credentials else None
    except ManagedSecretError as exc:
        raise DeliveryError("Managed Jira credential version is required.") from exc
    config = JiraConfig(
        env.get("RBI_JIRA_BASE_URL", ""),
        credentials["email"],
        credentials["api_token"],
        env.get("RBI_JIRA_PROJECT", ""),
        env.get("RBI_JIRA_ISSUE_TYPE", ""),
        credential_version=credential_version,
    )
    required = env.get("RBI_JIRA_REQUIRED_FIELDS", "")
    if required:
        names = tuple(dict.fromkeys(name.strip() for name in required.split(",") if name.strip()))
        object.__setattr__(config, "required_fields", (*config.required_fields, *names))
    raw_mapping = env.get("RBI_JIRA_FIELD_MAPPING", "")
    if raw_mapping:
        try:
            mapping = json.loads(raw_mapping)
        except ValueError as exc:
            raise DeliveryError("RBI_JIRA_FIELD_MAPPING must be a JSON object.") from exc
        if not isinstance(mapping, dict):
            raise DeliveryError("RBI_JIRA_FIELD_MAPPING must be a JSON object.")
        object.__setattr__(config, "field_mapping", tuple(mapping.items()))
        config.__post_init__()
    return config


@dataclass(frozen=True)
class JiraOutcome:
    status: str
    key: str | None = None
    url: str | None = None
    message: str = ""
    code: str | None = None


@dataclass(frozen=True)
class JiraValidationResult:
    state: str
    project_id: str | None = None
    project_key: str | None = None
    issue_type_id: str | None = None
    issue_type_name: str | None = None
    permissions: tuple[tuple[str, bool], ...] = ()
    credential_version: str | None = None
    diagnostics: tuple[dict, ...] = ()
    validated_at: str | None = None

    def as_diagnostics(self):
        return [dict(item) for item in self.diagnostics]


@dataclass(frozen=True)
class JiraFieldMetadataResult:
    """Safe, bounded metadata used to validate configured custom fields."""

    state: str
    fields: tuple[tuple[str, dict], ...] = ()
    diagnostics: tuple[dict, ...] = ()

    def as_fields(self):
        return {field: dict(metadata) for field, metadata in self.fields}

    def as_diagnostics(self):
        return [dict(item) for item in self.diagnostics]


def adf(text):
    text = safe_text(text)
    paragraphs = []
    for line in text.split("\n"):
        paragraph = {"type": "paragraph"}
        if line:
            paragraph["content"] = [{"type": "text", "text": line}]
        paragraphs.append(paragraph)
    return {"type": "doc", "version": 1, "content": paragraphs}


def _typed_custom_value(field_id, value, metadata):
    """Validate one normalized custom-field value against safe provider metadata."""
    field_type = metadata.get("type", "string")
    allowed = set(metadata.get("allowed_values") or ())
    if metadata.get("required") and not value:
        return None, {"field": field_id, "code": "required_value_missing",
                      "message": "The required custom field has no value."}
    if field_type in {"number", "float"}:
        try:
            parsed = float(value)
            if not math.isfinite(parsed):
                raise ValueError
            typed = int(parsed) if parsed.is_integer() else parsed
        except (TypeError, ValueError):
            return None, {"field": field_id, "code": "invalid_value_type",
                          "message": "The custom field value is not a valid number."}
    elif field_type in {"date"}:
        try:
            typed = date.fromisoformat(value).isoformat()
        except (TypeError, ValueError):
            return None, {"field": field_id, "code": "invalid_value_type",
                          "message": "The custom field value is not a valid date."}
    elif field_type in {"array", "list"}:
        values = [safe_text(item).strip() for item in value.split("\n") if safe_text(item).strip()]
        item_type = metadata.get("items") or "string"
        if item_type in {"option", "select", "any"}:
            if allowed and any(item not in allowed for item in values):
                return None, {"field": field_id, "code": "invalid_value",
                              "message": "The custom field value is not an allowed Jira value."}
            typed = [{"value": item} for item in values]
        elif item_type in {"string", "text", "textarea"}:
            typed = values
        else:
            return None, {"field": field_id, "code": "unsupported_field_type",
                          "message": "The configured custom field type is unsupported for preview."}
    elif field_type in {"option", "select", "any"}:
        if allowed and value not in allowed:
            return None, {"field": field_id, "code": "invalid_value",
                          "message": "The custom field value is not an allowed Jira value."}
        typed = {"value": value}
    elif field_type in {"string", "text", "textarea"}:
        typed = value
    elif field_type in {"user", "group"}:
        return None, {"field": field_id, "code": "unsupported_field_type",
                      "message": "User and group custom fields require provider identities and are not supported for preview."}
    else:
        return None, {"field": field_id, "code": "unsupported_field_type",
                      "message": "The configured custom field type is unsupported for preview."}
    return typed, None


class JiraClient:
    def __init__(self, config, opener=None):
        self.config = config
        self.opener = opener or build_opener(ProxyHandler({}), NoRedirect(), PublisherHTTPSHandler())

    def preview(self, story, marker):
        payload, diagnostics = self.preview_diagnostics(story, marker)
        blocking = [item for item in diagnostics if item.get("severity", "error") == "error"]
        if blocking:
            raise DeliveryError(blocking[0]["message"])
        return payload

    def preview_diagnostics(self, story, marker, field_metadata=None):
        """Return a safe payload and typed diagnostics without performing a write."""
        diagnostics = []
        if not MARKER.fullmatch(marker):
            return None, [{"field": "marker", "code": "invalid_marker", "message": "A valid Jira correlation marker is required."}]
        title = safe_text(story.get("title")).strip()
        description = safe_text(story.get("description")).strip()
        criteria = safe_text(story.get("acceptance_criteria")).strip()
        if not title or len(title) > 255:
            diagnostics.append({"field": "summary", "code": "required_value_missing",
                                "message": "Jira preview requires a summary (up to 255 characters)."})
        if not description:
            diagnostics.append({"field": "description", "code": "required_value_missing",
                                "message": "Jira preview requires a description."})
        if not criteria:
            diagnostics.append({"field": "acceptance_criteria", "code": "required_value_missing",
                                "message": "Jira preview requires acceptance criteria."})
        description = description + "\n\nAcceptance criteria\n" + criteria if description and criteria else description
        scope = safe_text(story.get("scope")).strip()
        links = []
        for key, heading in (("id", "Story ID"), ("source_url", "Source"), ("gap_id", "Gap"),
                             ("owner", "Owner")):
            value = safe_text(story.get(key)).strip()
            if value:
                if key in {"source_url", "gap_id"}:
                    links.append(f"{heading}: {value}")
                description += f"\n{heading}: {value}"
        if scope:
            description += f"\nScope: {scope}"
        if links:
            description += "\nLinks\n" + "\n".join(links)
        fields = {
            "project": {"key": self.config.project},
            "issuetype": {"name": self.config.issue_type},
            "summary": title,
            "description": adf(description),
            "labels": [marker],
        }
        due_date = safe_text(story.get("due_date")).strip()
        if due_date:
            try:
                if date.fromisoformat(due_date).isoformat() != due_date:
                    raise ValueError
            except ValueError:
                diagnostics.append({"field": "duedate", "code": "invalid_date", "message": "Jira due date must use YYYY-MM-DD."})
            else:
                fields["duedate"] = due_date
        mapping = dict(self.config.field_mapping)
        for jira_field, story_field in mapping.items():
            if story_field == "links":
                value = "\n".join(
                    safe_text(story.get(key)).strip() for key in ("source_url", "gap_id")
                    if safe_text(story.get(key)).strip()
                )
            else:
                value = safe_text(story.get(story_field)).strip()
            if value:
                fields[jira_field] = value
            elif jira_field in self.config.required_fields:
                diagnostics.append({"field": jira_field, "code": "required_value_missing",
                                    "message": f"Jira destination requires values for mapped fields: {jira_field}."})
        if missing := sorted(set(self.config.required_fields) - fields.keys() - mapping.keys()):
            diagnostics.extend(
                {"field": field, "code": "required_mapping_missing",
                 "message": "Jira destination requires an explicit mapping for this field: " + field}
                for field in missing
            )
        if field_metadata is not None:
            for jira_field, story_field in mapping.items():
                if jira_field not in field_metadata:
                    diagnostics.append({"field": jira_field, "code": "custom_field_unavailable",
                                        "message": "The configured custom field is unavailable for this Jira issue type."})
                    continue
                if jira_field not in fields:
                    if field_metadata[jira_field].get("required"):
                        diagnostics.append({"field": jira_field, "code": "required_value_missing",
                                            "message": "The required custom field has no value."})
                    continue
                typed, diagnostic = _typed_custom_value(jira_field, fields[jira_field], field_metadata[jira_field])
                if diagnostic:
                    diagnostics.append(diagnostic)
                else:
                    fields[jira_field] = typed
            for jira_field, metadata in field_metadata.items():
                if metadata.get("required") and jira_field not in fields and jira_field not in mapping:
                    diagnostics.append({"field": jira_field, "code": "required_mapping_missing",
                                        "message": "Jira requires a mapping for this required custom field."})
        return {"fields": fields}, diagnostics

    def create_field_metadata(self):
        """Read bounded create metadata; this endpoint never creates or searches issues."""
        if not self.config.project_id or not self.config.issue_type_id:
            return JiraFieldMetadataResult("failed", diagnostics=(
                {"code": "metadata_unavailable", "message": "Jira custom-field metadata is unavailable."},))
        response = self._read(
            f"/rest/api/3/issue/createmeta/{quote(self.config.project_id, safe='')}/issuetypes/"
            f"{quote(self.config.issue_type_id, safe='')}"
        )
        if isinstance(response, tuple):
            return JiraFieldMetadataResult("failed", diagnostics=(
                {"code": "metadata_unavailable", "message": "Jira custom-field metadata is unavailable."},))
        fields = response.get("fields")
        if not isinstance(fields, dict):
            return JiraFieldMetadataResult("failed", diagnostics=(
                {"code": "metadata_malformed", "message": "Jira returned invalid custom-field metadata."},))
        safe = {}
        for field_id, metadata in fields.items():
            if not CUSTOM_FIELD.fullmatch(str(field_id)) or not isinstance(metadata, dict):
                continue
            schema = metadata.get("schema") if isinstance(metadata.get("schema"), dict) else {}
            raw_allowed_values = metadata.get("allowedValues", [])
            if raw_allowed_values is None or not isinstance(raw_allowed_values, list) or len(raw_allowed_values) > 100:
                return JiraFieldMetadataResult("failed", diagnostics=(
                    {"code": "metadata_malformed", "message": "Jira returned invalid or unbounded custom-field metadata."},))
            safe[str(field_id)] = {
                "required": bool(metadata.get("required")),
                "type": schema.get("type") if isinstance(schema.get("type"), str) else "string",
                "items": schema.get("items") if isinstance(schema.get("items"), str) else None,
                "custom": schema.get("custom") if isinstance(schema.get("custom"), str) else None,
                "allowed_values": [
                    safe_text(item.get("value") or item.get("name"))
                    for item in raw_allowed_values
                    if isinstance(item, dict) and (item.get("value") is not None or item.get("name") is not None)
                ][:100],
            }
        return JiraFieldMetadataResult("valid", tuple(sorted(safe.items())), ())

    def _request(self, path, payload=None):
        credentials = f"{self.config.email}:{self.config.api_token}".encode()
        authorization = base64.b64encode(credentials).decode("ascii")
        body = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.config.base_url + path, data=body, headers={
            "Authorization": "Basic " + authorization,
            "Accept": "application/json",
            "Content-Type": "application/json",
        })
        with self.opener.open(request, timeout=10) as response:
            raw = response.read(1048577)
            if len(raw) > 1048576:
                raise ValueError("Jira response exceeded the local limit.")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError("Jira response was invalid.")
            return result

    def _read(self, path):
        """Perform a bounded read-only request and expose only a typed provider result."""
        try:
            return self._request(path)
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if status in {401, 403}:
                return None, "unauthorized"
            if status == 404:
                return None, "not_found"
            if 400 <= status < 500:
                return None, "provider_rejected"
            return None, "provider_unavailable"
        except (OSError, ValueError, TypeError, UnicodeError):
            return None, "malformed_response"

    def validate_target(self):
        """Validate a Jira target using read-only calls only; never call the issue endpoint."""
        checks = (
            ("/rest/api/3/myself", "site"),
            (f"/rest/api/3/project/{quote(self.config.project, safe='')}", "project"),
        )
        project_response = None
        for endpoint, kind in checks:
            response = self._read(endpoint)
            if isinstance(response, tuple):
                _, code = response
                diagnostic = {
                    "code": "target_unavailable" if kind == "site" and code == "provider_unavailable" else
                            "unauthorized" if code == "unauthorized" else
                            "project_unavailable" if kind == "project" else "target_unavailable",
                    "message": "Jira site could not be validated." if kind == "site" else
                               "The Jira project could not be validated.",
                }
                return JiraValidationResult("failed", credential_version=self.config.credential_version,
                                            diagnostics=(diagnostic,))
            if kind == "site" and (not isinstance(response.get("accountId"), str)
                                   or not response.get("accountId")):
                return JiraValidationResult("failed", credential_version=self.config.credential_version,
                                            diagnostics=({"code": "malformed_response", "message": "Jira returned an invalid site response."},))
            if kind == "site":
                continue
            project_response = response
            project_id = response.get("id")
            project_key = response.get("key")
            if (not isinstance(project_id, str) or not PROVIDER_ID.fullmatch(project_id)
                    or not isinstance(project_key, str) or not PROJECT_KEY.fullmatch(project_key)
                    or project_key != self.config.project):
                return JiraValidationResult("failed", credential_version=self.config.credential_version,
                                            diagnostics=({"code": "malformed_response", "message": "Jira returned an invalid project response."},))

        project_id = project_response["id"]
        project_key = project_response["key"]
        entries = []
        for page in range(10):
            issue_types = self._read(
                f"/rest/api/3/issue/createmeta/{quote(project_id, safe='')}/issuetypes?startAt={page * 100}&maxResults=100"
            )
            if isinstance(issue_types, tuple):
                _, code = issue_types
                return JiraValidationResult("failed", project_id=project_id, project_key=project_key,
                                            credential_version=self.config.credential_version,
                                            diagnostics=({"code": "issue_type_unavailable" if code == "not_found" else "target_unavailable",
                                                           "message": "The configured Jira issue type could not be validated."},))
            page_entries = issue_types.get("issueTypes", issue_types.get("values"))
            if not isinstance(page_entries, list) or any(not isinstance(item, dict) for item in page_entries):
                return JiraValidationResult("failed", project_id=project_id, project_key=project_key,
                                            credential_version=self.config.credential_version,
                                            diagnostics=({"code": "malformed_response", "message": "Jira returned an invalid issue-type response."},))
            entries.extend(page_entries)
            if issue_types.get("isLast") is not False or not page_entries:
                break
        requested = self.config.issue_type.casefold()
        selected = next((item for item in entries if str(item.get("id", "")) == self.config.issue_type
                         or isinstance(item.get("name"), str) and item["name"].casefold() == requested), None)
        if (not selected or not isinstance(selected.get("id"), str) or not PROVIDER_ID.fullmatch(selected["id"])
                or not isinstance(selected.get("name"), str) or not ISSUE_TYPE_REFERENCE.fullmatch(selected["name"].strip())):
            return JiraValidationResult("failed", project_id=project_id, project_key=project_key,
                                        credential_version=self.config.credential_version,
                                        diagnostics=({"code": "issue_type_unavailable", "message": "The configured Jira issue type is unavailable for this project."},))
        permission_response = self._read(
            "/rest/api/3/mypermissions?" + urlencode({"projectKey": project_key, "permissions": "CREATE_ISSUES,BROWSE_PROJECTS"})
        )
        if isinstance(permission_response, tuple):
            _, code = permission_response
            return JiraValidationResult("failed", project_id=project_id, project_key=project_key,
                                        issue_type_id=selected["id"], issue_type_name=selected["name"],
                                        credential_version=self.config.credential_version,
                                        diagnostics=({"code": "permission_check_unavailable" if code == "provider_unavailable" else "unauthorized",
                                                       "message": "Jira permissions could not be validated."},))
        permission_values = permission_response.get("permissions")
        required = ("CREATE_ISSUES", "BROWSE_PROJECTS")
        if (not isinstance(permission_values, dict)
                or any(not isinstance(permission_values.get(name), dict)
                       or not isinstance(permission_values[name].get("havePermission"), bool) for name in required)):
            return JiraValidationResult("failed", project_id=project_id, project_key=project_key,
                                        issue_type_id=selected["id"], issue_type_name=selected["name"],
                                        credential_version=self.config.credential_version,
                                        diagnostics=({"code": "malformed_response", "message": "Jira returned an invalid permission response."},))
        permissions = tuple((name, bool(permission_values[name]["havePermission"])) for name in required)
        missing = [name for name, allowed in permissions if not allowed]
        if missing:
            return JiraValidationResult("failed", project_id=project_id, project_key=project_key,
                                        issue_type_id=selected["id"], issue_type_name=selected["name"],
                                        permissions=permissions, credential_version=self.config.credential_version,
                                        diagnostics=({"code": "permission_missing",
                                                       "message": "Required Jira permissions are missing.",
                                                       "permissions": missing},))
        return JiraValidationResult(
            "valid", project_id=project_id, project_key=project_key,
            issue_type_id=selected["id"], issue_type_name=selected["name"], permissions=permissions,
            credential_version=self.config.credential_version,
            diagnostics=({"code": "validated", "message": "Jira target and required permissions validated.",
                           "permissions": [name for name, allowed in permissions if allowed]},),
            validated_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        )

    def _created(self, key):
        if isinstance(key, str) and ISSUE_KEY.fullmatch(key) and key.startswith(self.config.project + "-"):
            return JiraOutcome("created", key, f"{self.config.base_url}/browse/{key}")
        return JiraOutcome("uncertain", message="Jira did not return a valid issue key for this project.")

    def create(self, story, marker):
        """Attempt one write. An uncertain response must be reconciled before another write."""
        payload = self.preview(story, marker)
        return self.create_payload(payload, marker)

    def create_payload(self, payload, marker):
        """Write an already previewed payload without changing provider semantics."""
        if not MARKER.fullmatch(marker) or not isinstance(payload, dict):
            return JiraOutcome("uncertain", message="Jira issue creation is unconfirmed. Reconcile before retrying.")
        try:
            return self._created(self._request("/rest/api/3/issue", payload).get("key"))
        except HTTPError as exc:
            with exc:
                if exc.code in REJECTED_CREATE:
                    return JiraOutcome("failed", message=f"Jira rejected issue creation (HTTP {exc.code}).", code="provider_rejected")
                return JiraOutcome("uncertain", message=f"Jira issue creation is unconfirmed (HTTP {exc.code}).", code="uncertain_provider_result")
        except (OSError, ValueError):
            return JiraOutcome("uncertain", message="Jira issue creation is unconfirmed. Reconcile before retrying.", code="uncertain_provider_result")

    def lookup(self, marker):
        """Search by the stable label. Empty search results are never proof a retry is safe."""
        if not MARKER.fullmatch(marker):
            raise DeliveryError("A valid Jira correlation marker is required.")
        jql = f'project = "{self.config.project}" AND labels = "{marker}"'
        query = urlencode({"jql": jql, "maxResults": 2, "fields": "key,labels,project,issuetype"})
        try:
            result = self._request("/rest/api/3/search/jql?" + query)
            issues = result.get("issues")
            if not isinstance(issues, list) or any(not isinstance(issue, dict) for issue in issues):
                raise ValueError("Jira search response was invalid.")
            if len(issues) == 1 and result.get("isLast") is True and not result.get("nextPageToken"):
                issue = issues[0]
                fields = issue.get("fields") if isinstance(issue.get("fields"), dict) else {}
                labels = fields.get("labels")
                project = fields.get("project")
                issue_type = fields.get("issuetype")
                type_matches = isinstance(issue_type, dict) and (
                    str(issue_type.get("id", "")) == self.config.issue_type
                    or str(issue_type.get("name", "")).casefold() == self.config.issue_type.casefold()
                )
                if (not isinstance(labels, list) or marker not in labels
                        or not isinstance(project, dict) or project.get("key") != self.config.project
                        or not type_matches):
                    return JiraOutcome("uncertain", message="The Jira search result did not match the pinned issue identity.", code="mismatched_match")
                outcome = self._created(issue.get("key"))
                return outcome if outcome.status == "created" else replace(outcome, code="mismatched_match")
            if not issues and result.get("isLast") is True and not result.get("nextPageToken"):
                return JiraOutcome("not_found", message="No indexed match. A previous write may still be pending.", code="no_unique_match")
            return JiraOutcome("uncertain", message="The Jira search could not confirm a unique match.", code="ambiguous_or_paginated")
        except HTTPError as exc:
            code = "provider_unavailable" if exc.code >= 500 else "provider_rejected"
            exc.close()
            return JiraOutcome("uncertain", message="Jira reconciliation could not complete.", code=code)
        except (OSError, ValueError):
            return JiraOutcome("uncertain", message="Jira reconciliation could not complete.", code="malformed_response")


class JiraIntegrationError(DeliveryError):
    """A safe workspace integration operation failure."""

    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class JiraIntegrationService:
    """Workspace-owned immutable Jira sandbox revisions and safe audit history."""

    def __init__(self, store, env=None, client_factory=JiraClient):
        self.store = store
        self.env = os.environ if env is None else env
        self.client_factory = client_factory

    def _admin(self, context):
        from .authorization import AuthorizationDenied, require_context

        if context is None:
            raise AuthorizationDenied("context_required")
        current = require_context(context, self.store, roles={"product"})
        if current.role != "product" or current.entities is not None:
            raise AuthorizationDenied("role_denied")
        return current

    @staticmethod
    def _actor(context, actor_ref):
        # Audit attribution is always bound to the authenticated context; callers
        # cannot rewrite immutable history by supplying a different actor_ref.
        return context.identity_ref

    @staticmethod
    def _decode(row):
        if row is None:
            return None
        result = dict(row)
        try:
            result["diagnostics"] = json.loads(result.get("diagnostics") or "[]")
        except (TypeError, ValueError, UnicodeError):
            result["diagnostics"] = [{"code": "diagnostics_unavailable", "message": "Diagnostics are unavailable."}]
        result["enabled"] = bool(result.get("enabled"))
        return result

    def _current_row(self, db):
        return db.execute(
            "SELECT * FROM jira_integration_revision WHERE workspace_key = ? ORDER BY revision DESC LIMIT 1",
            (self.store.workspace_key,),
        ).fetchone()

    def _insert(self, db, values):
        columns = ("workspace_key", "revision", "site", "project_key", "project_id", "issue_type",
                   "issue_type_id", "secret_reference", "credential_version", "validation_state", "enabled",
                   "validated_at", "diagnostics", "actor_ref")
        statement = f"INSERT INTO jira_integration_revision ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})"
        if getattr(self.store, "dialect", "sqlite") == "postgres":
            statement += " RETURNING id"
        cursor = db.execute(statement, values)
        row_id = cursor.fetchone()[0] if getattr(self.store, "dialect", "sqlite") == "postgres" else cursor.lastrowid
        if row_id is None:
            row_id = db.execute(
                "SELECT id FROM jira_integration_revision WHERE workspace_key = ? AND revision = ?",
                (values[0], values[1]),
            ).fetchone()[0]
        return row_id

    def _audit(self, db, revision_id, action, outcome, code, actor_ref, request_id):
        db.execute(
            "INSERT INTO jira_integration_audit (workspace_key, integration_revision_id, action, outcome, code, actor_ref, request_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (self.store.workspace_key, revision_id, action, outcome, code, actor_ref, request_id or "unknown"),
        )

    def _new_revision(self, db, current, *, site, project_key, project_id, issue_type, issue_type_id,
                      secret_reference, credential_version, validation_state, enabled, validated_at,
                      diagnostics, actor_ref, action, outcome, code, request_id):
        revision = int(current["revision"]) + 1 if current else 1
        revision_id = self._insert(db, (
            self.store.workspace_key, revision, site, project_key, project_id, issue_type, issue_type_id,
            secret_reference, credential_version, validation_state, int(bool(enabled)), validated_at,
            json.dumps(diagnostics, ensure_ascii=False, sort_keys=True, separators=(",", ":")), actor_ref,
        ))
        self._audit(db, revision_id, action, outcome, code, actor_ref, request_id)
        return revision_id

    def save(self, site, project_key, issue_type, secret_reference, *, context=None, actor_ref=None, request_id=None):
        current = self._admin(context)
        try:
            site = jira_site(site)
            project_key = _safe_identifier(project_key, "project key")
            issue_type = _safe_identifier(issue_type, "issue type", ISSUE_TYPE_REFERENCE)
            secret_reference = validate_secret_reference(secret_reference)
        except DeliveryError as exc:
            raise JiraIntegrationError("invalid_configuration", str(exc)) from exc
        actor_ref = self._actor(current, actor_ref)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current_row = self._current_row(db)
            revision_id = self._new_revision(
                db, current_row, site=site, project_key=project_key, project_id=None, issue_type=issue_type,
                issue_type_id=None, secret_reference=secret_reference, credential_version=None,
                validation_state="unvalidated", enabled=False, validated_at=None,
                diagnostics=[{"code": "unvalidated", "message": "Validation is required before enablement."}],
                actor_ref=actor_ref, action="save", outcome="saved", code="unvalidated", request_id=request_id,
            )
            return self._decode(db.execute("SELECT * FROM jira_integration_revision WHERE id = ?", (revision_id,)).fetchone())

    def current(self, *, context=None):
        self._admin(context)
        with closing(self.store.connect()) as db:
            return self._decode(self._current_row(db))

    def audit_history(self, *, context=None, limit=100):
        self._admin(context)
        try:
            limit = max(1, min(int(limit), 200))
        except (TypeError, ValueError) as exc:
            raise JiraIntegrationError("invalid_request", "The requested audit history is invalid.") from exc
        with closing(self.store.connect()) as db:
            return [dict(row) for row in db.execute(
                "SELECT id, integration_revision_id, action, outcome, code, actor_ref, request_id, created_at "
                "FROM jira_integration_audit WHERE workspace_key = ? ORDER BY id DESC LIMIT ?",
                (self.store.workspace_key, limit),
            ).fetchall()]

    def validate(self, *, context=None, actor_ref=None, request_id=None):
        current = self._admin(context)
        actor_ref = self._actor(current, actor_ref)
        with closing(self.store.connect()) as db:
            current_row = self._current_row(db)
        if current_row is None:
            raise JiraIntegrationError("not_configured", "Configure a Jira sandbox target before validation.")
        original_revision = int(current_row["revision"])
        site = current_row["site"]
        diagnostics = []
        try:
            allowlist = jira_sandbox_allowlist(self.env)
            if site not in allowlist:
                result = JiraValidationResult(
                    "failed", credential_version=current_row["credential_version"],
                    diagnostics=({"code": "target_not_approved", "message": "The Jira site is not in the approved sandbox allowlist."},),
                )
            else:
                config = jira_config_from_provider(site, current_row["project_key"], current_row["issue_type"],
                                                   current_row["secret_reference"], self.env)
                try:
                    result = self.client_factory(config).validate_target()
                except (OSError, ValueError, TypeError, UnicodeError) as exc:
                    result = JiraValidationResult(
                        "failed", credential_version=current_row["credential_version"],
                        diagnostics=({
                            "code": "provider_unavailable",
                            "message": "The Jira provider could not be reached safely.",
                        },),
                    )
        except DeliveryError as exc:
            result = JiraValidationResult(
                "failed", credential_version=current_row["credential_version"],
                diagnostics=({"code": getattr(exc, "code", "provider_configuration"), "message": str(exc)},),
            )
        if not result.diagnostics:
            diagnostics = [{"code": "validation_failed", "message": "Jira validation failed."}]
        else:
            diagnostics = result.as_diagnostics()
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            latest_row = self._current_row(db)
            if latest_row is None or int(latest_row["revision"]) != original_revision:
                revision_id = self._new_revision(
                    db, latest_row, site=latest_row["site"], project_key=latest_row["project_key"],
                    project_id=latest_row["project_id"], issue_type=latest_row["issue_type"],
                    issue_type_id=latest_row["issue_type_id"], secret_reference=latest_row["secret_reference"],
                    credential_version=latest_row["credential_version"], validation_state="failed", enabled=False,
                    validated_at=None,
                    diagnostics=[{"code": "stale_validation", "message": "Configuration changed; validate the current revision again."}],
                    actor_ref=actor_ref, action="failure", outcome="failed", code="stale_validation", request_id=request_id,
                )
                return self._decode(db.execute("SELECT * FROM jira_integration_revision WHERE id = ?", (revision_id,)).fetchone())
            if site not in jira_sandbox_allowlist(self.env):
                result = JiraValidationResult(
                    "failed", credential_version=current_row["credential_version"],
                    diagnostics=({"code": "target_not_approved", "message": "The Jira site is not in the approved sandbox allowlist."},),
                )
                diagnostics = result.as_diagnostics()
            revision_id = self._new_revision(
                db, latest_row, site=site, project_key=result.project_key or latest_row["project_key"],
                project_id=result.project_id, issue_type=result.issue_type_name or latest_row["issue_type"],
                issue_type_id=result.issue_type_id, secret_reference=latest_row["secret_reference"],
                credential_version=result.credential_version, validation_state=result.state, enabled=False,
                validated_at=result.validated_at, diagnostics=diagnostics, actor_ref=actor_ref,
                action="validate", outcome="validated" if result.state == "valid" else "failed",
                code=diagnostics[0].get("code", "validation_failed"), request_id=request_id,
            )
            return self._decode(db.execute("SELECT * FROM jira_integration_revision WHERE id = ?", (revision_id,)).fetchone())

    def enable(self, *, context=None, actor_ref=None, request_id=None):
        current = self._admin(context)
        actor_ref = self._actor(current, actor_ref)
        with closing(self.store.connect()) as db:
            current_row = self._current_row(db)
        if current_row is None:
            raise JiraIntegrationError("not_configured", "Configure a Jira sandbox target before enablement.")
        checked_revision = int(current_row["revision"])
        if current_row["validation_state"] != "valid":
            with closing(self.store.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                latest_row = self._current_row(db)
                revision_id = self._new_revision(
                    db, latest_row, site=latest_row["site"], project_key=latest_row["project_key"],
                    project_id=latest_row["project_id"], issue_type=latest_row["issue_type"],
                    issue_type_id=latest_row["issue_type_id"], secret_reference=latest_row["secret_reference"],
                    credential_version=latest_row["credential_version"], validation_state="failed", enabled=False,
                    validated_at=None,
                    diagnostics=[{"code": "validation_required", "message": "A successful current Jira validation is required before enablement."}],
                    actor_ref=actor_ref, action="failure", outcome="failed", code="validation_required", request_id=request_id,
                )
            raise JiraIntegrationError("validation_required", "A successful current Jira validation is required before enablement.")
        try:
            if current_row["site"] not in jira_sandbox_allowlist(self.env):
                with closing(self.store.connect()) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    latest_row = self._current_row(db)
                    self._new_revision(
                        db, latest_row, site=latest_row["site"], project_key=latest_row["project_key"],
                        project_id=latest_row["project_id"], issue_type=latest_row["issue_type"],
                        issue_type_id=latest_row["issue_type_id"], secret_reference=latest_row["secret_reference"],
                        credential_version=latest_row["credential_version"], validation_state="failed", enabled=False,
                        validated_at=None,
                        diagnostics=[{"code": "target_not_approved", "message": "The Jira site is not in the approved sandbox allowlist."}],
                        actor_ref=actor_ref, action="failure", outcome="failed", code="target_not_approved", request_id=request_id,
                    )
                raise JiraIntegrationError("stale_validation", "Jira target approval changed; validate the current configuration again.")
        except DeliveryError as exc:
            raise JiraIntegrationError("stale_validation", "Jira target approval is unavailable; validate the current configuration again.") from exc
        try:
            config = jira_config_from_provider(current_row["site"], current_row["project_key"], current_row["issue_type"],
                                               current_row["secret_reference"], self.env)
        except DeliveryError as exc:
            with closing(self.store.connect()) as db, db:
                self._new_revision(
                    db, current_row, site=current_row["site"], project_key=current_row["project_key"],
                    project_id=current_row["project_id"], issue_type=current_row["issue_type"],
                    issue_type_id=current_row["issue_type_id"], secret_reference=current_row["secret_reference"],
                    credential_version=self.env.get("RBI_JIRA_CREDENTIAL_VERSION"), validation_state="failed",
                    enabled=False, validated_at=None,
                    diagnostics=[{"code": "stale_validation", "message": "Jira credentials changed; validate the current configuration again."}],
                    actor_ref=actor_ref, action="failure", outcome="failed", code="stale_validation", request_id=request_id,
                )
            raise JiraIntegrationError("stale_validation", "Jira credentials no longer match the validated version.") from exc
        if config.credential_version != current_row["credential_version"]:
            with closing(self.store.connect()) as db, db:
                self._new_revision(
                    db, current_row, site=current_row["site"], project_key=current_row["project_key"],
                    project_id=current_row["project_id"], issue_type=current_row["issue_type"],
                    issue_type_id=current_row["issue_type_id"], secret_reference=current_row["secret_reference"],
                    credential_version=config.credential_version, validation_state="failed", enabled=False,
                    validated_at=None,
                    diagnostics=[{"code": "stale_validation", "message": "Jira credentials changed; validate the current configuration again."}],
                    actor_ref=actor_ref, action="failure", outcome="failed", code="stale_validation", request_id=request_id,
                )
            raise JiraIntegrationError("stale_validation", "Jira credentials changed; validate the current configuration again.")
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            latest_row = self._current_row(db)
            if (latest_row is None or int(latest_row["revision"]) != checked_revision
                    or latest_row["validation_state"] != "valid"):
                if latest_row is not None:
                    revision_id = self._new_revision(
                        db, latest_row, site=latest_row["site"], project_key=latest_row["project_key"],
                        project_id=latest_row["project_id"], issue_type=latest_row["issue_type"],
                        issue_type_id=latest_row["issue_type_id"], secret_reference=latest_row["secret_reference"],
                        credential_version=latest_row["credential_version"], validation_state="failed", enabled=False,
                        validated_at=None,
                        diagnostics=[{"code": "stale_validation", "message": "Configuration changed; validate the current revision again."}],
                        actor_ref=actor_ref, action="failure", outcome="failed", code="stale_validation", request_id=request_id,
                    )
                raise JiraIntegrationError("stale_validation", "Configuration changed; validate the current revision again.")
            revision_id = self._new_revision(
                db, latest_row, site=latest_row["site"], project_key=latest_row["project_key"],
                project_id=latest_row["project_id"], issue_type=latest_row["issue_type"],
                issue_type_id=latest_row["issue_type_id"], secret_reference=latest_row["secret_reference"],
                credential_version=latest_row["credential_version"], validation_state="valid", enabled=True,
                validated_at=latest_row["validated_at"], diagnostics=json.loads(latest_row["diagnostics"]),
                actor_ref=actor_ref, action="enable", outcome="enabled", code="enabled", request_id=request_id,
            )
            return self._decode(db.execute("SELECT * FROM jira_integration_revision WHERE id = ?", (revision_id,)).fetchone())

    def disable(self, *, context=None, actor_ref=None, request_id=None):
        current = self._admin(context)
        actor_ref = self._actor(current, actor_ref)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current_row = self._current_row(db)
            if current_row is None:
                raise JiraIntegrationError("not_configured", "Configure a Jira sandbox target before disablement.")
            revision_id = self._new_revision(
                db, current_row, site=current_row["site"], project_key=current_row["project_key"],
                project_id=current_row["project_id"], issue_type=current_row["issue_type"],
                issue_type_id=current_row["issue_type_id"], secret_reference=current_row["secret_reference"],
                credential_version=current_row["credential_version"], validation_state=current_row["validation_state"],
                enabled=False, validated_at=current_row["validated_at"], diagnostics=json.loads(current_row["diagnostics"]),
                actor_ref=actor_ref, action="disable", outcome="disabled", code="disabled", request_id=request_id,
            )
            return self._decode(db.execute("SELECT * FROM jira_integration_revision WHERE id = ?", (revision_id,)).fetchone())


def _mapping_value(value):
    if not isinstance(value, dict) or any(
        not isinstance(field, str) or not CUSTOM_FIELD.fullmatch(field)
        or not isinstance(source, str) or source not in JIRA_MAPPING_FIELDS
        for field, source in value.items()
    ) or len(value) > 100:
        raise DeliveryError("Jira field mapping is invalid.")
    return {field: value[field] for field in sorted(value)}


def _required_fields(env):
    raw = env.get("RBI_JIRA_REQUIRED_FIELDS", "")
    extras = tuple(dict.fromkeys(item.strip() for item in raw.split(",") if item.strip())) if raw else ()
    if any(not isinstance(item, str) or not item for item in extras):
        raise DeliveryError("Jira required fields are invalid.")
    return tuple(dict.fromkeys(("summary", "description", "project", "issuetype", "labels", *extras)))


class JiraMappingService:
    """Workspace-scoped, immutable Jira mapping revisions and pure batch previews."""

    def __init__(self, store, env=None, client_factory=JiraClient):
        self.store = store
        self.env = os.environ if env is None else env
        self.client_factory = client_factory

    def _product(self, context, entity=None, revision=None):
        from .authorization import AuthorizationDenied, require_context

        current = require_context(context, self.store, entity=entity, revision=revision, roles={"product"})
        if current.role != "product" or current.entities is not None:
            raise AuthorizationDenied("role_denied")
        return current

    def _reader(self, context):
        from .authorization import AuthorizationDenied, require_context

        current = require_context(context, self.store, roles={"product", "audit"})
        if current.role not in {"product", "audit"} or current.entities is not None:
            raise AuthorizationDenied("role_denied")
        return current

    @staticmethod
    def _decode_mapping(row):
        if row is None:
            return None
        result = dict(row)
        try:
            result["mapping"] = json.loads(result.get("mapping") or "{}")
            result["required_fields"] = json.loads(result.get("required_fields") or "[]")
        except (TypeError, ValueError, UnicodeError) as exc:
            raise JiraIntegrationError("corrupt_evidence", "The Jira mapping evidence is unavailable.") from exc
        if (not isinstance(result["mapping"], dict) or not isinstance(result["required_fields"], list)
                or any(not isinstance(field, str) for field in result["required_fields"])):
            raise JiraIntegrationError("corrupt_evidence", "The Jira mapping evidence is unavailable.")
        return result

    @staticmethod
    def _decode_snapshot(row):
        if row is None:
            return None
        result = dict(row)
        for field_name, default in (("story_pins", []), ("payload", []), ("diagnostics", [])):
            try:
                result[field_name] = json.loads(result.get(field_name) or json.dumps(default))
            except (TypeError, ValueError, UnicodeError) as exc:
                raise JiraIntegrationError("corrupt_evidence", "The Jira preview evidence is unavailable.") from exc
        if (not isinstance(result["story_pins"], list) or not isinstance(result["payload"], list)
                or not isinstance(result["diagnostics"], list)):
            raise JiraIntegrationError("corrupt_evidence", "The Jira preview evidence is unavailable.")
        result["eligible"] = bool(result.get("eligible"))
        return result

    def _mapping_row(self, db):
        return db.execute(
            "SELECT * FROM jira_mapping_revision WHERE workspace_key = ? ORDER BY revision DESC LIMIT 1",
            (self.store.workspace_key,),
        ).fetchone()

    def _target_row(self, db):
        return db.execute(
            "SELECT * FROM jira_integration_revision WHERE workspace_key = ? ORDER BY revision DESC LIMIT 1",
            (self.store.workspace_key,),
        ).fetchone()

    def _insert_mapping(self, db, mapping, required, actor_ref, source, request_id=None):
        current = self._mapping_row(db)
        revision = int(current["revision"]) + 1 if current else 1
        values = (self.store.workspace_key, revision,
                  json.dumps(mapping, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                  json.dumps(required, ensure_ascii=False, separators=(",", ":")), source, actor_ref,
                  request_id or "unknown")
        statement = (
            "INSERT INTO jira_mapping_revision (workspace_key, revision, mapping, required_fields, source, actor_ref, request_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)"
        )
        if getattr(self.store, "dialect", "sqlite") == "postgres":
            statement += " RETURNING id"
        cursor = db.execute(statement, values)
        row_id = cursor.fetchone()[0] if getattr(self.store, "dialect", "sqlite") == "postgres" else cursor.lastrowid
        return row_id or db.execute(
            "SELECT id FROM jira_mapping_revision WHERE workspace_key = ? AND revision = ?",
            (self.store.workspace_key, revision),
        ).fetchone()[0]

    def current_mapping(self, *, context=None):
        self._reader(context)
        with closing(self.store.connect()) as db:
            return self._decode_mapping(self._mapping_row(db))

    def apply_mapping(self, config, *, context=None):
        """Apply the current workspace mapping to an existing Product handoff config."""
        from .authorization import AuthorizationDenied

        try:
            mapping = self.current_mapping(context=context)
        except AuthorizationDenied:
            # Entity-scoped Product handoffs retain the legacy environment mapping;
            # workspace mappings are deliberately workspace-wide only.
            return config
        if mapping is None:
            return config
        return replace(config, required_fields=tuple(mapping["required_fields"]),
                       field_mapping=tuple(mapping["mapping"].items()))

    def save_mapping(self, mapping, *, context=None, request_id=None):
        current = self._product(context)
        try:
            mapping = _mapping_value(mapping)
            required = _required_fields(self.env)
        except DeliveryError as exc:
            raise JiraIntegrationError("invalid_mapping", str(exc)) from exc
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row_id = self._insert_mapping(db, mapping, required, current.identity_ref, "product",
                                           request_id or current.request_id)
            return self._decode_mapping(db.execute(
                "SELECT * FROM jira_mapping_revision WHERE id = ?", (row_id,)).fetchone())

    def _initial_mapping(self, db, actor_ref):
        row = self._mapping_row(db)
        if row is not None:
            return self._decode_mapping(row)
        raw = self.env.get("RBI_JIRA_FIELD_MAPPING", "")
        mapping = {}
        if raw:
            try:
                mapping = _mapping_value(json.loads(raw))
            except (TypeError, ValueError, UnicodeError, DeliveryError) as exc:
                raise JiraIntegrationError("invalid_mapping", "The configured Jira field mapping is invalid.") from exc
        required = _required_fields(self.env)
        row_id = self._insert_mapping(db, mapping, required, actor_ref, "environment-default", "environment-default")
        return self._decode_mapping(db.execute(
            "SELECT * FROM jira_mapping_revision WHERE id = ?", (row_id,)).fetchone())

    def _config(self, target, mapping):
        try:
            config = jira_config_from_provider(target["site"], target["project_key"], target["issue_type"],
                                               target["secret_reference"], self.env)
            return JiraConfig(
                config.base_url, config.email, config.api_token, config.project, config.issue_type,
                required_fields=tuple(mapping["required_fields"]),
                field_mapping=tuple(mapping["mapping"].items()),
                credential_version=config.credential_version,
                project_id=target["project_id"], issue_type_id=target["issue_type_id"],
            )
        except DeliveryError as exc:
            raise JiraIntegrationError("target_unavailable", "The current Jira target is unavailable for preview.") from exc

    @staticmethod
    def _story_digest(story):
        safe = {key: story.get(key) for key in sorted(story) if key not in {"source_text", "prompt", "provider_response"}}
        return sha256(json.dumps(safe, ensure_ascii=True, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()

    def _assessment(self, identifier, expected, context):
        from .workflow import active_stories, decode
        current = self._product(context, revision=expected)
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT * FROM assessment_revision WHERE workspace_key = ? AND assessment = ? ORDER BY revision DESC LIMIT 1",
                (self.store.workspace_key, identifier),
            ).fetchone()
        if row is None or int(row["revision"]) != expected:
            raise JiraIntegrationError("stale_input", "The assessment changed; request a new preview.")
        record = decode(row)
        data = record["data"]
        if not data.get("compliance") or not data.get("product_approval"):
            raise JiraIntegrationError("approval_required", "Current Compliance and Product approvals are required for preview.")
        return current, record, data, active_stories(data)

    def preview(self, identifier, expected, *, context=None, origin="", request_id=None):
        from .workflow import linked_gap_ids

        current, record, data, stories = self._assessment(identifier, expected, context)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            target = self._target_row(db)
            if target is None or not bool(target["enabled"]) or target["validation_state"] != "valid":
                raise JiraIntegrationError("target_unavailable", "An enabled current Jira target is required for preview.")
            mapping = self._initial_mapping(db, current.identity_ref)
        config = self._config(target, mapping)
        client = self.client_factory(config)
        field_metadata = {}
        mapping_values = mapping["mapping"]
        if mapping_values:
            metadata_result = client.create_field_metadata()
            if metadata_result.state != "valid":
                metadata_diagnostics = metadata_result.as_diagnostics()
            else:
                metadata_diagnostics = []
                field_metadata = metadata_result.as_fields()
        else:
            metadata_diagnostics = []
        payload = []
        diagnostics = []
        pins = []
        for story in stories:
            story_id = str(story["id"])
            story_identity = f"{identifier}-{story_id}"
            prepared = {**story, "id": story_identity}
            if origin:
                prepared["source_url"] = origin.rstrip("/") + str(story.get("source_url") or "")
                gap_ids = linked_gap_ids(story) if story.get("gap_id") is not None or story.get("linked_gaps") else []
                prepared["gap_id"] = "\n".join(
                    f"{origin.rstrip('/')}/assessments/{identifier}?revision={record['revision']}#gap-{gap_id}"
                    for gap_id in gap_ids
                )
            marker = correlation_marker(self.store.workspace_key, "/".join((target["site"], target["project_key"])), story_identity)
            story_payload, story_diagnostics = client.preview_diagnostics(prepared, marker, field_metadata)
            if metadata_diagnostics:
                story_diagnostics = story_diagnostics + [dict(item) for item in metadata_diagnostics]
            payload.append({"story_id": story_id, "marker": marker, "payload": story_payload})
            diagnostics.extend({"story_id": story_id, **item} for item in story_diagnostics)
            pins.append({"story_id": story_id, "revision": record["revision"], "digest": self._story_digest(story)})
        eligible = bool(stories) and not diagnostics
        snapshot_material = {
            "workspace": self.store.workspace_key, "target": target["revision"], "mapping": mapping["revision"],
            "assessment": identifier, "assessment_revision": record["revision"], "pins": pins,
            "request": request_id or "unknown",
        }
        snapshot_id = "jprev_" + sha256(json.dumps(snapshot_material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:32]
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT id FROM jira_preview_snapshot WHERE snapshot_id = ?", (snapshot_id,)).fetchone()
            if row is None:
                db.execute(
                    "INSERT INTO jira_preview_snapshot (workspace_key, snapshot_id, target_revision, mapping_revision, "
                    "assessment, assessment_revision, story_pins, payload, diagnostics, eligible, actor_ref, request_id, membership_version) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (self.store.workspace_key, snapshot_id, target["revision"], mapping["revision"], identifier,
                     record["revision"], json.dumps(pins, separators=(",", ":")),
                     json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                     json.dumps(diagnostics, ensure_ascii=False, separators=(",", ":")), int(eligible),
                     current.identity_ref, request_id or current.request_id or "unknown", current.membership_version),
                )
            stored = db.execute("SELECT * FROM jira_preview_snapshot WHERE snapshot_id = ?", (snapshot_id,)).fetchone()
        return self._snapshot_with_staleness(self._decode_snapshot(stored), current)

    def _snapshot_with_staleness(self, result, context):
        if result is None:
            return None
        stale = []
        with closing(self.store.connect()) as db:
            target = self._target_row(db)
            mapping = self._mapping_row(db)
            assessment = db.execute(
                "SELECT * FROM assessment_revision WHERE workspace_key = ? AND assessment = ? ORDER BY revision DESC LIMIT 1",
                (self.store.workspace_key, result["assessment"]),
            ).fetchone()
        if target is None or not bool(target["enabled"]) or target["validation_state"] != "valid" or int(target["revision"]) != result["target_revision"]:
            stale.append("target_changed")
        if mapping is None or int(mapping["revision"]) != result["mapping_revision"]:
            stale.append("mapping_changed")
        if assessment is None or int(assessment["revision"]) != result["assessment_revision"]:
            stale.append("assessment_changed")
        if assessment is not None:
            from .workflow import active_stories
            data = json.loads(assessment["payload"])
            current_pins = {str(story["id"]): self._story_digest(story) for story in active_stories(data)}
            saved_pins = {str(item["story_id"]): item["digest"] for item in result["story_pins"]}
            if current_pins != saved_pins:
                stale.append("story_changed")
            if not data.get("compliance") or not data.get("product_approval"):
                stale.append("approval_changed")
        if getattr(context, "membership_version", None) is not None and context.membership_version != result.get("membership_version"):
            stale.append("access_changed")
        result["stale"] = bool(stale)
        result["stale_codes"] = list(dict.fromkeys(stale))
        result["usable"] = bool(result["eligible"] and not result["stale"])
        return result

    def snapshot(self, snapshot_id, *, context=None):
        current = self._reader(context)
        if not isinstance(snapshot_id, str) or not re.fullmatch(r"jprev_[a-f0-9]{32}", snapshot_id):
            raise JiraIntegrationError("not_found", "The requested preview snapshot is unavailable.")
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT * FROM jira_preview_snapshot WHERE workspace_key = ? AND snapshot_id = ?",
                (self.store.workspace_key, snapshot_id),
            ).fetchone()
        if row is None:
            raise JiraIntegrationError("not_found", "The requested preview snapshot is unavailable.")
        return self._snapshot_with_staleness(self._decode_snapshot(row), current)


class JiraDispatchService:
    """Durable, workspace-scoped Jira creation intents and per-story outcomes."""

    _KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}\Z")
    _INTENT = re.compile(r"jintent_[a-f0-9]{32}\Z")
    _ATTEMPT = re.compile(r"jattempt_[a-f0-9]{32}\Z")
    _EVIDENCE = re.compile(r"revidence_[a-f0-9]{32}\Z")
    _DECISION = re.compile(r"rdecision_[a-f0-9]{32}\Z")
    RECONCILIATION_AGE_SECONDS = 15 * 60

    def __init__(self, store, env=None, client_factory=JiraClient):
        self.store = store
        self.env = os.environ if env is None else env
        self.client_factory = client_factory

    def _product(self, context):
        from .authorization import AuthorizationDenied, require_context

        current = require_context(context, self.store, roles={"product"})
        if current.role != "product" or current.entities is not None:
            raise AuthorizationDenied("role_denied")
        return current

    @staticmethod
    def _decode_json(value, default):
        try:
            decoded = json.loads(value or json.dumps(default))
        except (TypeError, ValueError, UnicodeError) as exc:
            raise JiraIntegrationError("corrupt_evidence", "The Jira dispatch evidence is unavailable.") from exc
        if not isinstance(decoded, type(default)):
            raise JiraIntegrationError("corrupt_evidence", "The Jira dispatch evidence is unavailable.")
        return decoded

    @staticmethod
    def _safe_key(value):
        return isinstance(value, str) and ISSUE_KEY.fullmatch(value)

    def _state(self, db, snapshot_id, identifier, expected, story_id, context):
        from .authorization import AuthorizationDenied
        from .workflow import active_stories, decode

        if not isinstance(snapshot_id, str) or not re.fullmatch(r"jprev_[a-f0-9]{32}", snapshot_id):
            raise JiraIntegrationError("preview_required", "A current usable Jira mapping preview is required.")
        try:
            story_id = str(int(story_id))
        except (TypeError, ValueError):
            story_id = str(story_id or "")
        snapshot_row = db.execute(
            "SELECT * FROM jira_preview_snapshot WHERE workspace_key = ? AND snapshot_id = ?",
            (self.store.workspace_key, snapshot_id),
        ).fetchone()
        if snapshot_row is None:
            raise JiraIntegrationError("preview_required", "A current usable Jira mapping preview is required.")
        snapshot = dict(snapshot_row)
        snapshot["story_pins"] = self._decode_json(snapshot.get("story_pins"), [])
        snapshot["payload"] = self._decode_json(snapshot.get("payload"), [])
        snapshot["diagnostics"] = self._decode_json(snapshot.get("diagnostics"), [])
        if not snapshot.get("eligible") or snapshot["diagnostics"]:
            raise JiraIntegrationError("preview_ineligible", "The Jira mapping preview is not eligible for dispatch.")
        target = db.execute(
            "SELECT * FROM jira_integration_revision WHERE workspace_key = ? ORDER BY revision DESC LIMIT 1",
            (self.store.workspace_key,),
        ).fetchone()
        mapping = db.execute(
            "SELECT * FROM jira_mapping_revision WHERE workspace_key = ? ORDER BY revision DESC LIMIT 1",
            (self.store.workspace_key,),
        ).fetchone()
        assessment_row = db.execute(
            "SELECT * FROM assessment_revision WHERE workspace_key = ? AND assessment = ? ORDER BY revision DESC LIMIT 1",
            (self.store.workspace_key, identifier),
        ).fetchone()
        if (target is None or not bool(target["enabled"]) or target["validation_state"] != "valid"
                or int(target["revision"]) != int(snapshot["target_revision"])
                or mapping is None or int(mapping["revision"]) != int(snapshot["mapping_revision"])
                or assessment_row is None or int(assessment_row["revision"]) != int(snapshot["assessment_revision"])
                or int(snapshot["assessment"]) != int(identifier)
                or int(expected) != int(snapshot["assessment_revision"])):
            raise JiraIntegrationError("stale_input", "The Jira preview is stale; request a new preview.")
        data = json.loads(assessment_row["payload"])
        if not isinstance(data, dict) or not data.get("compliance") or not data.get("product_approval"):
            raise JiraIntegrationError("approval_required", "Current Compliance and Product approvals are required.")
        for approval in (data.get("compliance"), data.get("product_approval")):
            approval_revision = approval.get("revision") if isinstance(approval, dict) else None
            if (not isinstance(approval, dict) or isinstance(approval_revision, bool)
                    or not isinstance(approval_revision, int)):
                raise JiraIntegrationError("stale_input", "The approval pins are malformed; request a new preview.")
        current = context
        if not current.identity_ref.startswith("local:"):
            membership = db.execute(
                """SELECT * FROM workspace_membership
                   WHERE workspace_key = ? AND identity_ref = ?
                     AND (CAST(? AS TEXT) IS NULL OR issuer = ?)
                   ORDER BY version DESC LIMIT 1""",
                (self.store.workspace_key, current.identity_ref, current.issuer, current.issuer),
            ).fetchone()
            if membership is None or not bool(membership["active"]):
                raise AuthorizationDenied("role_denied")
            if int(membership["version"]) != int(current.membership_version or 0):
                raise JiraIntegrationError("access_changed", "Workspace access changed; review the handoff before dispatch.")
            if membership["role"] != "product" or membership["grants"] is not None:
                raise AuthorizationDenied("role_denied")
        if current.membership_version is not None and snapshot.get("membership_version") != current.membership_version:
            raise JiraIntegrationError("access_changed", "Workspace access changed; review the handoff before dispatch.")
        stories = active_stories(data)
        saved_pins = {
            str(pin.get("story_id")): (pin.get("revision"), pin.get("digest"))
            for pin in snapshot["story_pins"]
        }
        current_pins = {
            str(story["id"]): (int(assessment_row["revision"]), JiraMappingService._story_digest(story))
            for story in stories
        }
        if current_pins != saved_pins:
            raise JiraIntegrationError("stale_input", "An approved story changed; request a new preview.")
        story = next((item for item in stories if str(item.get("id")) == story_id), None)
        if story is None:
            raise JiraIntegrationError("stale_input", "The approved story is no longer active.")
        snapshot_item = next((item for item in snapshot["payload"] if str(item.get("story_id")) == story_id), None)
        if (not isinstance(snapshot_item, dict) or not MARKER.fullmatch(snapshot_item.get("marker", ""))
                or not isinstance(snapshot_item.get("payload"), dict)):
            raise JiraIntegrationError("corrupt_evidence", "The Jira preview evidence is unavailable.")
        return {
            "snapshot": snapshot, "target": target, "mapping": mapping, "assessment": assessment_row,
            "data": data, "story": story, "story_id": story_id, "snapshot_item": snapshot_item,
            "marker": snapshot_item["marker"], "context": current,
        }

    @staticmethod
    def _fingerprint(state, snapshot_id, idempotency_key):
        material = {
            "workspace": state["target"]["workspace_key"], "snapshot": snapshot_id,
            "target": state["snapshot"]["target_revision"], "mapping": state["snapshot"]["mapping_revision"],
            "assessment": state["assessment"]["assessment"], "assessment_revision": state["assessment"]["revision"],
            "story_id": state["story_id"], "story_digest": JiraMappingService._story_digest(state["story"]),
            "marker": state["marker"], "idempotency_key": idempotency_key,
        }
        return sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @staticmethod
    def _row_result(intent, attempt, outcome, reused=False):
        result = {
            "story_id": intent["story_id"], "intent_id": intent["intent_id"],
            "attempt_id": attempt["attempt_id"], "marker": intent["marker"],
            "request_id": attempt["request_id"], "reused": bool(reused),
        }
        if outcome is None:
            result.update(status="in_progress", issue_key=None, issue_url=None, failure_code="provider_in_progress")
        else:
            result.update(status=outcome["status"], issue_key=outcome["issue_key"],
                          issue_url=outcome["issue_url"], failure_code=outcome["failure_code"])
        return result

    def _latest_attempt(self, db, intent_id):
        return db.execute(
            """SELECT a.*, o.status AS outcome_status, o.issue_key, o.issue_url, o.failure_code
               FROM jira_dispatch_attempt AS a
               LEFT JOIN jira_dispatch_outcome AS o ON o.attempt_id = a.attempt_id
               WHERE a.intent_id = ? ORDER BY a.attempt_number DESC LIMIT 1""", (intent_id,)
        ).fetchone()

    @staticmethod
    def _latest_reconciliation_evidence(db, attempt_id):
        return db.execute(
            "SELECT * FROM jira_reconciliation_evidence WHERE attempt_id = ? ORDER BY id DESC LIMIT 1",
            (attempt_id,),
        ).fetchone()

    @staticmethod
    def _latest_reconciliation_decision(db, attempt_id):
        return db.execute(
            "SELECT * FROM jira_reconciliation_decision WHERE attempt_id = ? ORDER BY id DESC LIMIT 1",
            (attempt_id,),
        ).fetchone()

    @staticmethod
    def _age_seconds(created_at):
        try:
            parsed = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return 0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0, int((datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds()))

    @staticmethod
    def _reconciliation_result(intent, attempt, *, status, resolution, evidence_code,
                               issue_key=None, issue_url=None, reused=False, decision=None):
        return {
            "intent_id": intent["intent_id"], "attempt_id": attempt["attempt_id"],
            "story_id": intent["story_id"], "marker": intent["marker"],
            "status": status, "resolution": resolution, "evidence_code": evidence_code,
            "issue_key": issue_key, "issue_url": issue_url, "decision": decision,
            "reused": bool(reused),
        }

    @staticmethod
    def _evidence_resolution(status, code):
        if status == "succeeded":
            return "confirmed_success"
        if code == "provider_rejected":
            return "confirmed_failure"
        if code == "claim_younger_than_15_minutes":
            return "reconciliation_not_yet_due"
        if code == "operator_abandon":
            return "abandoned"
        return "still_uncertain"

    @staticmethod
    def _safe_reconciliation_code(value, fallback="malformed_response"):
        return value if isinstance(value, str) and SAFE_RECONCILIATION_CODE.fullmatch(value) else fallback

    @staticmethod
    def _validate_rationale(value):
        if (not isinstance(value, str) or not value.strip() or len(value) > 256
                or any(ord(char) < 32 for char in value)
                or re.search(r"(?i)\b(?:secret|password|api[_ -]?key|bearer|credential|document excerpt)\b", value)):
            raise JiraIntegrationError("invalid_decision", "The reconciliation rationale is invalid or contains restricted content.")
        return value.strip()

    def _record_reconciliation(self, intent, attempt, *, status, resolution, evidence_code,
                               actor_ref, request_id, issue_key=None, issue_url=None,
                               decision=None, rationale=None):
        """Append one bounded evidence row and optional operator decision."""
        evidence_code = self._safe_reconciliation_code(evidence_code)
        if decision is not None:
            rationale = self._validate_rationale(rationale)
        evidence_id = "revidence_" + sha256(f"{attempt['attempt_id']}:{request_id}".encode()).hexdigest()[:32]
        decision_id = "rdecision_" + sha256(f"{attempt['attempt_id']}:{request_id}:decision".encode()).hexdigest()[:32]
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM jira_reconciliation_evidence WHERE attempt_id = ? AND request_id = ?",
                (attempt["attempt_id"], request_id),
            ).fetchone()
            if existing is not None:
                saved_decision = db.execute(
                    "SELECT decision, rationale FROM jira_reconciliation_decision WHERE attempt_id = ? AND request_id = ?",
                    (attempt["attempt_id"], request_id),
                ).fetchone()
                if ((decision is None) != (saved_decision is None)
                        or saved_decision is not None and (saved_decision["decision"] != decision
                                                           or saved_decision["rationale"] != rationale)):
                    raise JiraIntegrationError("idempotency_conflict", "The reconciliation request identity is bound to different instructions.")
                return self._reconciliation_result(
                    intent, attempt, status=existing["status"],
                    resolution=self._evidence_resolution(existing["status"], existing["evidence_code"]),
                    evidence_code=existing["evidence_code"], issue_key=existing["issue_key"],
                    issue_url=existing["issue_url"], reused=True,
                    decision=saved_decision["decision"] if saved_decision else None,
                )
            db.execute(
                """INSERT INTO jira_reconciliation_evidence
                   (evidence_id, workspace_key, intent_id, attempt_id, status, evidence_code,
                    issue_key, issue_url, actor_ref, request_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (evidence_id, self.store.workspace_key, intent["intent_id"], attempt["attempt_id"],
                 status, evidence_code, issue_key, issue_url, actor_ref, request_id),
            )
            if decision is not None:
                if decision not in {"hold", "abandon"}:
                    raise JiraIntegrationError("invalid_decision", "The reconciliation decision is invalid.")
                db.execute(
                    """INSERT INTO jira_reconciliation_decision
                       (decision_id, workspace_key, intent_id, attempt_id, decision, rationale, actor_ref, request_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (decision_id, self.store.workspace_key, intent["intent_id"], attempt["attempt_id"],
                     decision, rationale.strip(), actor_ref, request_id),
                )
        return self._reconciliation_result(
            intent, attempt, status=status, resolution=resolution, evidence_code=evidence_code,
            issue_key=issue_key, issue_url=issue_url, decision=decision,
        )

    def _pinned_lookup_client(self, intent, client):
        if client is not None:
            client_config = getattr(client, "config", None)
            if client_config is None or (
                    (getattr(client_config, "base_url", "") or "").rstrip("/") != intent["site"].rstrip("/")
                    or getattr(client_config, "project", None) != intent["project_key"]
                    or getattr(client_config, "issue_type", None) != intent["issue_type"]):
                raise JiraIntegrationError("target_mismatch", "The Jira client does not match the pinned target.")
            if not callable(getattr(client, "lookup", None)):
                raise JiraIntegrationError("unsupported_client", "The Jira reconciliation client cannot perform a lookup.")
            return client
        try:
            current = jira_config_from_env(self.env)
            if current is None or current.base_url.rstrip("/") != intent["site"].rstrip("/"):
                raise JiraIntegrationError("pinned_target_unavailable", "The pinned Jira target is unavailable.")
            config = JiraConfig(
                intent["site"], current.email, current.api_token, intent["project_key"], intent["issue_type"],
                credential_version=current.credential_version, project_id=intent["project_id"],
                issue_type_id=intent["issue_type_id"],
            )
            return self.client_factory(config)
        except JiraIntegrationError:
            raise
        except (DeliveryError, KeyError, TypeError, ValueError) as exc:
            raise JiraIntegrationError("pinned_target_unavailable", "The pinned Jira target is unavailable.") from exc

    def _reconciliation_pin_issue(self, intent, context):
        """Return the first current-state drift that must keep lookup on hold."""
        from .workflow import active_stories

        with closing(self.store.connect()) as db:
            target = db.execute(
                "SELECT * FROM jira_integration_revision WHERE workspace_key = ? ORDER BY revision DESC LIMIT 1",
                (self.store.workspace_key,),
            ).fetchone()
            mapping = db.execute(
                "SELECT * FROM jira_mapping_revision WHERE workspace_key = ? ORDER BY revision DESC LIMIT 1",
                (self.store.workspace_key,),
            ).fetchone()
            assessment = db.execute(
                "SELECT * FROM assessment_revision WHERE workspace_key = ? AND assessment = ? ORDER BY revision DESC LIMIT 1",
                (self.store.workspace_key, intent["assessment"]),
            ).fetchone()
        if target is None or int(target["revision"]) != int(intent["target_revision"]):
            return "target_changed"
        if mapping is None or int(mapping["revision"]) != int(intent["mapping_revision"]):
            return "mapping_changed"
        if assessment is None or int(assessment["revision"]) != int(intent["assessment_revision"]):
            return "assessment_changed"
        try:
            data = json.loads(assessment["payload"])
            story = next((item for item in active_stories(data) if str(item.get("id")) == str(intent["story_id"])), None)
        except (TypeError, ValueError, KeyError):
            return "assessment_changed"
        if story is None or JiraMappingService._story_digest(story) != intent["story_digest"]:
            return "story_changed"
        for key, pin_name in (("compliance", "compliance_approval_revision"), ("product_approval", "product_approval_revision")):
            approval = data.get(key)
            if not isinstance(approval, dict) or approval.get("revision") != intent[pin_name]:
                return "approval_changed"
        if (context.membership_version is not None and intent["membership_version"] is not None
                and int(context.membership_version) != int(intent["membership_version"])):
            return "access_changed"
        return None

    def reconcile_intent(self, intent_id, *, context=None, client=None, request_id=None,
                         decision=None, rationale=None, assessment=None):
        """Reconcile one durable attempt using lookup-only provider evidence."""
        current = self._product(context)
        if not isinstance(intent_id, str) or not self._INTENT.fullmatch(intent_id):
            raise JiraIntegrationError("not_found", "The requested Jira handoff is unavailable.")
        if not isinstance(request_id, str) or not self._KEY.fullmatch(request_id):
            request_id = current.request_id or ("reconcile-" + intent_id[-16:])
        with closing(self.store.connect()) as db:
            intent = db.execute(
                "SELECT * FROM jira_creation_intent WHERE workspace_key = ? AND intent_id = ?",
                (self.store.workspace_key, intent_id),
            ).fetchone()
            if intent is None:
                raise JiraIntegrationError("not_found", "The requested Jira handoff is unavailable.")
            if assessment is not None and str(intent["assessment"]) != str(assessment):
                raise JiraIntegrationError("not_found", "The requested Jira handoff is unavailable.")
            attempt = self._latest_attempt(db, intent_id)
            if attempt is None:
                raise JiraIntegrationError("not_found", "The requested Jira attempt is unavailable.")
            prior_evidence = self._latest_reconciliation_evidence(db, attempt["attempt_id"])
            prior_decision = self._latest_reconciliation_decision(db, attempt["attempt_id"])
        if decision is not None:
            if decision not in {"hold", "abandon"}:
                raise JiraIntegrationError("invalid_decision", "The reconciliation decision is invalid.")
            rationale = self._validate_rationale(rationale)
            if attempt["outcome_status"] in {"succeeded", "failed"}:
                raise JiraIntegrationError("terminal_attempt", "A terminal Jira attempt cannot receive a new disposition.")
            return self._record_reconciliation(
                intent, attempt, status="held", resolution="abandoned" if decision == "abandon" else "still_uncertain",
                evidence_code="operator_hold" if decision == "hold" else "operator_abandon",
                actor_ref=current.identity_ref, request_id=request_id, decision=decision, rationale=rationale,
            )
        if prior_evidence is not None and prior_evidence["request_id"] == request_id:
            return self._record_reconciliation(
                intent, attempt, status=prior_evidence["status"],
                resolution=self._evidence_resolution(prior_evidence["status"], prior_evidence["evidence_code"]),
                evidence_code=prior_evidence["evidence_code"], actor_ref=current.identity_ref,
                request_id=request_id, issue_key=prior_evidence["issue_key"], issue_url=prior_evidence["issue_url"],
            )
        if attempt["outcome_status"] == "succeeded":
            return self._record_reconciliation(
                intent, attempt, status="succeeded", resolution="confirmed_success",
                evidence_code="dispatch_outcome_succeeded", actor_ref=current.identity_ref,
                request_id=request_id, issue_key=attempt["issue_key"], issue_url=attempt["issue_url"],
            )
        if attempt["outcome_status"] == "failed":
            if attempt["failure_code"] != "provider_rejected":
                return self._record_reconciliation(
                    intent, attempt, status="held", resolution="still_uncertain",
                    evidence_code="failure_requires_verification", actor_ref=current.identity_ref,
                    request_id=request_id,
                )
            return self._record_reconciliation(
                intent, attempt, status="held", resolution="confirmed_failure",
                evidence_code=attempt["failure_code"] or "provider_rejected", actor_ref=current.identity_ref,
                request_id=request_id,
            )
        pin_issue = self._reconciliation_pin_issue(intent, current)
        if pin_issue:
            return self._record_reconciliation(
                intent, attempt, status="held", resolution="still_uncertain", evidence_code=pin_issue,
                actor_ref=current.identity_ref, request_id=request_id,
            )
        if self._age_seconds(attempt["created_at"]) < self.RECONCILIATION_AGE_SECONDS:
            return self._record_reconciliation(
                intent, attempt, status="in_progress", resolution="reconciliation_not_yet_due",
                evidence_code="claim_younger_than_15_minutes", actor_ref=current.identity_ref,
                request_id=request_id,
            )
        try:
            provider = self._pinned_lookup_client(intent, client)
            result = provider.lookup(intent["marker"])
        except JiraIntegrationError as exc:
            if exc.code in {"pinned_target_unavailable", "target_mismatch", "unsupported_client"}:
                return self._record_reconciliation(
                    intent, attempt, status="held", resolution="still_uncertain", evidence_code=exc.code,
                    actor_ref=current.identity_ref, request_id=request_id,
                )
            raise
        except Exception:
            result = JiraOutcome("uncertain", code="provider_unavailable")
        if not isinstance(result, JiraOutcome):
            result = JiraOutcome("uncertain", code="malformed_response")
        if result.status == "created" and self._safe_key(result.key) and result.key.startswith(intent["project_key"] + "-"):
            issue_url = f"{intent['site'].rstrip('/')}/browse/{result.key}"
            return self._record_reconciliation(
                intent, attempt, status="succeeded", resolution="confirmed_success",
                evidence_code="unique_match", actor_ref=current.identity_ref, request_id=request_id,
                issue_key=result.key, issue_url=issue_url,
            )
        code = self._safe_reconciliation_code(result.code or ("no_unique_match" if result.status == "not_found" else "ambiguous_or_paginated"))
        if code == "provider_rejected":
            return self._record_reconciliation(
                intent, attempt, status="held", resolution="confirmed_failure", evidence_code=code,
                actor_ref=current.identity_ref, request_id=request_id,
            )
        return self._record_reconciliation(
            intent, attempt, status="held", resolution="still_uncertain",
            evidence_code=code, actor_ref=current.identity_ref, request_id=request_id,
        )

    def _claim(self, state, snapshot_id, idempotency_key, request_id, actor_ref):
        fingerprint = self._fingerprint(state, snapshot_id, idempotency_key)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            # Re-read every pin under the write lock. The caller's snapshot is
            # only an input; it is never treated as authorization by itself.
            state = self._state(db, snapshot_id, state["assessment"]["assessment"], state["assessment"]["revision"], state["story_id"], state["context"])
            request = db.execute(
                "SELECT a.*, o.status AS outcome_status, o.issue_key, o.issue_url, o.failure_code, i.* "
                "FROM jira_dispatch_attempt AS a JOIN jira_creation_intent AS i ON i.intent_id = a.intent_id "
                "LEFT JOIN jira_dispatch_outcome AS o ON o.attempt_id = a.attempt_id "
                "WHERE a.workspace_key = ? AND a.idempotency_key = ?",
                (self.store.workspace_key, idempotency_key),
            ).fetchone()
            if request is not None:
                if request["request_fingerprint"] != fingerprint:
                    raise JiraIntegrationError("idempotency_conflict", "The idempotency key is bound to a different dispatch request.")
                intent = {key: request[key] for key in request.keys() if key in {
                    "intent_id", "story_id", "marker"}}
                attempt = {key: request[key] for key in request.keys() if key in {
                    "attempt_id", "request_id"}}
                outcome = None if request["outcome_status"] is None else {
                    "status": request["outcome_status"], "issue_key": request["issue_key"],
                    "issue_url": request["issue_url"], "failure_code": request["failure_code"],
                }
                return self._row_result(intent, attempt, outcome, reused=True)
            prior = db.execute(
                "SELECT * FROM jira_creation_intent WHERE workspace_key = ? AND assessment = ? AND story_id = ? ORDER BY id DESC LIMIT 1",
                (self.store.workspace_key, state["assessment"]["assessment"], state["story_id"]),
            ).fetchone()
            target = state["target"]
            if prior is not None:
                prior_attempt = self._latest_attempt(db, prior["intent_id"])
                prior_decision = self._latest_reconciliation_decision(db, prior_attempt["attempt_id"]) if prior_attempt else None
                same_pins = all(prior[name] == value for name, value in (
                    ("target_revision", state["snapshot"]["target_revision"]),
                    ("project_id", target["project_id"]), ("site", target["site"]),
                    ("mapping_revision", state["snapshot"]["mapping_revision"]),
                    ("assessment_revision", state["assessment"]["revision"]),
                    ("story_revision", state["assessment"]["revision"]),
                    ("story_digest", JiraMappingService._story_digest(state["story"])),
                    ("marker", state["marker"]),
                ))
                if not same_pins:
                    if (not prior_decision or prior_decision["decision"] != "abandon"
                            or int(prior["target_revision"]) == int(state["snapshot"]["target_revision"])):
                        raise JiraIntegrationError("prior_intent_review", "A prior Jira handoff has changed pins and requires review.")
                    prior = None
                intent = prior
            if prior is None:
                material = f"{self.store.workspace_key}:{target['revision']}:{target['project_id']}:{state['assessment']['assessment']}:{state['story_id']}"
                intent_id = "jintent_" + sha256(material.encode()).hexdigest()[:32]
                db.execute(
                    """INSERT INTO jira_creation_intent
                       (intent_id, workspace_key, snapshot_id, target_revision, site, project_key, project_id,
                        issue_type, issue_type_id, mapping_revision, assessment, assessment_revision, story_id,
                        story_revision, story_digest, marker, compliance_approval_revision, product_approval_revision,
                        membership_version, actor_ref)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (intent_id, self.store.workspace_key, snapshot_id, state["snapshot"]["target_revision"],
                     target["site"], target["project_key"], target["project_id"], target["issue_type"],
                     target["issue_type_id"], state["snapshot"]["mapping_revision"], state["assessment"]["assessment"],
                     state["assessment"]["revision"], state["story_id"], state["assessment"]["revision"],
                     JiraMappingService._story_digest(state["story"]), state["marker"],
                     int(state["data"]["compliance"]["revision"]),
                     int(state["data"]["product_approval"]["revision"]),
                     state["context"].membership_version, actor_ref),
                )
                intent = db.execute("SELECT * FROM jira_creation_intent WHERE intent_id = ?", (intent_id,)).fetchone()
            latest = self._latest_attempt(db, intent["intent_id"])
            if latest is not None:
                reconciled = self._latest_reconciliation_evidence(db, latest["attempt_id"])
                if reconciled is not None and reconciled["status"] == "succeeded":
                    return self._row_result(
                        intent, latest,
                        {"status": "succeeded", "issue_key": reconciled["issue_key"],
                         "issue_url": reconciled["issue_url"], "failure_code": None},
                        reused=True,
                    )
            if latest is not None and latest["outcome_status"] in {"succeeded", "uncertain"}:
                return self._row_result(
                    intent, latest,
                    {"status": latest["outcome_status"], "issue_key": latest["issue_key"],
                     "issue_url": latest["issue_url"], "failure_code": latest["failure_code"]},
                    reused=True,
                )
            if latest is not None and latest["outcome_status"] is None:
                return self._row_result(intent, latest, None, reused=True)
            attempt_number = int(latest["attempt_number"]) + 1 if latest is not None else 1
            attempt_id = "jattempt_" + sha256(f"{intent['intent_id']}:{attempt_number}:{idempotency_key}".encode()).hexdigest()[:32]
            db.execute(
                """INSERT INTO jira_dispatch_attempt
                   (attempt_id, intent_id, workspace_key, idempotency_key, request_fingerprint, request_id, actor_ref, attempt_number)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (attempt_id, intent["intent_id"], self.store.workspace_key, idempotency_key, fingerprint,
                 request_id, actor_ref, attempt_number),
            )
            db.execute(
                """INSERT INTO jira_dispatch_audit
                   (workspace_key, intent_id, attempt_id, story_id, event, code, request_id)
                   VALUES (?, ?, ?, ?, 'claimed', 'claimed', ?)""",
                (self.store.workspace_key, intent["intent_id"], attempt_id, state["story_id"], request_id),
            )
            return {"claimed": True, "state": state, "intent": intent, "attempt_id": attempt_id,
                    "request_id": request_id, "fingerprint": fingerprint}

    def _record_outcome(self, claim, outcome):
        state = claim["state"]
        result = outcome if isinstance(outcome, JiraOutcome) else JiraOutcome("uncertain")
        target = state["target"]
        if result.status == "created" and self._safe_key(result.key) and str(result.key).startswith(target["project_key"] + "-"):
            status, issue_key = "succeeded", result.key
            issue_url, failure_code = f"{target['site'].rstrip('/')}/browse/{issue_key}", None
        elif result.status == "failed":
            status, issue_key, issue_url, failure_code = "failed", None, None, self._safe_reconciliation_code(result.code, "provider_rejected")
        else:
            status, issue_key, issue_url, failure_code = "uncertain", None, None, "uncertain_provider_result"
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM jira_dispatch_outcome WHERE attempt_id = ?", (claim["attempt_id"],)
            ).fetchone()
            if existing is not None:
                return self._row_result(claim["intent"],
                                        {"attempt_id": claim["attempt_id"], "request_id": claim["request_id"]},
                                        existing, reused=True)
            db.execute(
                """INSERT INTO jira_dispatch_outcome
                   (attempt_id, workspace_key, status, issue_key, issue_url, failure_code)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (claim["attempt_id"], self.store.workspace_key, status, issue_key, issue_url, failure_code),
            )
            db.execute(
                """INSERT INTO jira_dispatch_audit
                   (workspace_key, intent_id, attempt_id, story_id, event, code, request_id)
                   VALUES (?, ?, ?, ?, 'outcome_recorded', ?, ?)""",
                (self.store.workspace_key, claim["intent"]["intent_id"], claim["attempt_id"],
                 state["story_id"], failure_code or status, claim["request_id"]),
            )
            row = db.execute("SELECT * FROM jira_dispatch_outcome WHERE attempt_id = ?", (claim["attempt_id"],)).fetchone()
        return self._row_result(claim["intent"],
                                {"attempt_id": claim["attempt_id"], "request_id": claim["request_id"]}, row)

    def dispatch_story(self, identifier, expected, story_id, snapshot_id, *, context=None, client=None,
                       idempotency_key=None, request_id=None, origin=""):
        current = self._product(context)
        if not isinstance(idempotency_key, str) or not self._KEY.fullmatch(idempotency_key):
            raise JiraIntegrationError("invalid_request", "A bounded idempotency key is required for Jira dispatch.")
        if not isinstance(request_id, str) or not self._KEY.fullmatch(request_id):
            request_id = current.request_id or idempotency_key
        with closing(self.store.connect()) as db:
            state = self._state(db, snapshot_id, identifier, expected, story_id, current)
        if client is not None and not callable(getattr(client, "create_payload", None)):
            raise JiraIntegrationError("unsupported_client", "The Jira dispatch client cannot write the approved payload.")
        if client is not None and getattr(client, "config", None) is not None:
            client_config = client.config
            if ((getattr(client_config, "base_url", "") or "").rstrip("/") != state["target"]["site"].rstrip("/")
                    or getattr(client_config, "project", None) != state["target"]["project_key"]
                    or getattr(client_config, "issue_type", None) != state["target"]["issue_type"]):
                raise JiraIntegrationError("target_mismatch", "The Jira client does not match the validated target.")
        current = self._product(context)
        state["context"] = current
        claim = self._claim(state, snapshot_id, idempotency_key, request_id, current.identity_ref)
        if not claim.get("claimed"):
            return claim
        target = claim["state"]["target"]
        if client is None:
            try:
                mapping = self._decode_json(claim["state"]["mapping"]["mapping"], {})
                required = self._decode_json(claim["state"]["mapping"]["required_fields"], [])
                config = jira_config_from_provider(target["site"], target["project_key"], target["issue_type"],
                                                   target["secret_reference"], self.env)
                config = JiraConfig(config.base_url, config.email, config.api_token, config.project, config.issue_type,
                                    required_fields=tuple(required), field_mapping=tuple(mapping.items()),
                                    credential_version=config.credential_version, project_id=target["project_id"],
                                    issue_type_id=target["issue_type_id"])
                client = self.client_factory(config)
            except (DeliveryError, JiraIntegrationError, KeyError, TypeError, ValueError):
                return self._record_outcome(claim, JiraOutcome("failed", code="configuration_unavailable"))
        try:
            payload = claim["state"]["snapshot_item"]["payload"]
            outcome = client.create_payload(payload, claim["state"]["marker"])
        except Exception:
            outcome = JiraOutcome("uncertain")
        return self._record_outcome(claim, outcome)

    def dispatch_batch(self, identifier, expected, snapshot_id, stories, *, context=None, client=None,
                       idempotency_key=None, request_id=None, origin=""):
        if not isinstance(idempotency_key, str) or not self._KEY.fullmatch(idempotency_key):
            raise JiraIntegrationError("invalid_request", "A bounded idempotency key is required for Jira dispatch.")
        story_list = list(stories)
        if not story_list:
            raise JiraIntegrationError("preview_ineligible", "The Jira preview contains no approved stories for dispatch.")
        with closing(self.store.connect()) as db:
            self._state(db, snapshot_id, identifier, expected, str(story_list[0]["id"]), self._product(context))
        results = {}
        for story in story_list:
            story_id = str(story["id"])
            story_key = f"{idempotency_key}:{story_id}"
            if len(story_key) > 64:
                story_key = sha256(story_key.encode()).hexdigest()
            try:
                results[story_id] = self.dispatch_story(
                    identifier, expected, story_id, snapshot_id, context=context, client=client,
                    idempotency_key=story_key, request_id=request_id or story_key, origin=origin,
                )
            except JiraIntegrationError as exc:
                results[story_id] = {
                    "story_id": story_id, "intent_id": None, "attempt_id": None,
                    "marker": None, "request_id": request_id or story_key,
                    "reused": False, "status": "failed", "issue_key": None,
                    "issue_url": None, "failure_code": exc.code,
                }
        return results
