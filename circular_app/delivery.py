"""CSV export and gated Jira Cloud transport for approved delivery work."""
import base64
import csv
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from io import StringIO
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .sources import NoRedirect, PublisherHTTPSHandler
from .secrets import ManagedSecretError, required_value, require_contract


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
HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net")
CUSTOM_FIELD = re.compile(r"customfield_[0-9]+")
REJECTED_CREATE = {400, 401, 403, 404, 405, 413, 415, 422}
JIRA_MAPPING_FIELDS = frozenset(CSV_FIELDS)


def cell_text(value):
    if value is None:
        return ""
    if isinstance(value, (tuple, list)):
        return "\n".join(str(line) for line in value)
    return str(value)


def safe_cell(value):
    raw = cell_text(value)
    visible = re.sub(r"^[\s\ufeff]+", "", raw)
    if raw.startswith(("\t", "\r", "\n")) or visible.startswith(("=", "+", "-", "@")):
        return "'" + raw
    return raw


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
                or not self.credential_version.strip()
                or any(ord(char) < 32 for char in self.credential_version)):
            raise DeliveryError("Jira credential version is invalid.")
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


def adf(text):
    paragraphs = []
    for line in text.split("\n"):
        paragraph = {"type": "paragraph"}
        if line:
            paragraph["content"] = [{"type": "text", "text": line}]
        paragraphs.append(paragraph)
    return {"type": "doc", "version": 1, "content": paragraphs}


class JiraClient:
    def __init__(self, config, opener=None):
        self.config = config
        self.opener = opener or build_opener(ProxyHandler({}), NoRedirect(), PublisherHTTPSHandler())

    def preview(self, story, marker):
        if not MARKER.fullmatch(marker):
            raise DeliveryError("A valid Jira correlation marker is required.")
        title = cell_text(story.get("title")).strip()
        description = cell_text(story.get("description")).strip()
        criteria = cell_text(story.get("acceptance_criteria")).strip()
        if not title or len(title) > 255 or not description or not criteria:
            raise DeliveryError("Jira preview requires a summary (up to 255 characters), description and acceptance criteria.")
        description = description + "\n\nAcceptance criteria\n" + criteria
        for key, heading in (("id", "Story ID"), ("source_url", "Source"), ("gap_id", "Gap"),
                             ("owner", "Owner")):
            value = cell_text(story.get(key)).strip()
            if value:
                description += f"\n{heading}: {value}"
        fields = {
            "project": {"key": self.config.project},
            "issuetype": {"name": self.config.issue_type},
            "summary": title,
            "description": adf(description),
            "labels": [marker],
        }
        due_date = cell_text(story.get("due_date")).strip()
        if due_date:
            try:
                if date.fromisoformat(due_date).isoformat() != due_date:
                    raise ValueError
            except ValueError as exc:
                raise DeliveryError("Jira due date must use YYYY-MM-DD.") from exc
            fields["duedate"] = due_date
        mapping = dict(self.config.field_mapping)
        for jira_field, story_field in mapping.items():
            value = cell_text(story.get(story_field)).strip()
            if value:
                fields[jira_field] = value
        if missing := sorted(set(self.config.required_fields) - fields.keys() - mapping.keys()):
            raise DeliveryError("Jira destination requires unmapped fields: " + ", ".join(missing))
        if missing_values := sorted(
                field for field in self.config.required_fields
                if field in mapping and not fields.get(field)):
            raise DeliveryError("Jira destination requires values for mapped fields: " + ", ".join(missing_values))
        return {"fields": fields}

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

    def _created(self, key):
        if isinstance(key, str) and ISSUE_KEY.fullmatch(key) and key.startswith(self.config.project + "-"):
            return JiraOutcome("created", key, f"{self.config.base_url}/browse/{key}")
        return JiraOutcome("uncertain", message="Jira did not return a valid issue key for this project.")

    def create(self, story, marker):
        """Attempt one write. An uncertain response must be reconciled before another write."""
        payload = self.preview(story, marker)
        try:
            return self._created(self._request("/rest/api/3/issue", payload).get("key"))
        except HTTPError as exc:
            with exc:
                if exc.code in REJECTED_CREATE:
                    return JiraOutcome("failed", message=f"Jira rejected issue creation (HTTP {exc.code}).")
                return JiraOutcome("uncertain", message=f"Jira issue creation is unconfirmed (HTTP {exc.code}).")
        except (OSError, ValueError):
            return JiraOutcome("uncertain", message="Jira issue creation is unconfirmed. Reconcile before retrying.")

    def lookup(self, marker):
        """Search by the stable label. Empty search results are never proof a retry is safe."""
        if not MARKER.fullmatch(marker):
            raise DeliveryError("A valid Jira correlation marker is required.")
        jql = f'project = "{self.config.project}" AND labels = "{marker}"'
        query = urlencode({"jql": jql, "maxResults": 2, "fields": "key"})
        try:
            result = self._request("/rest/api/3/search/jql?" + query)
            issues = result.get("issues")
            if not isinstance(issues, list) or any(not isinstance(issue, dict) for issue in issues):
                raise ValueError("Jira search response was invalid.")
            if len(issues) == 1 and result.get("isLast") is True and not result.get("nextPageToken"):
                return self._created(issues[0].get("key"))
            if not issues and result.get("isLast") is True and not result.get("nextPageToken"):
                return JiraOutcome("not_found", message="No indexed match. A previous write may still be pending.")
            return JiraOutcome("uncertain", message="The Jira search could not confirm a unique match.")
        except HTTPError as exc:
            exc.close()
            return JiraOutcome("uncertain", message="Jira reconciliation could not complete.")
        except (OSError, ValueError):
            return JiraOutcome("uncertain", message="Jira reconciliation could not complete.")
