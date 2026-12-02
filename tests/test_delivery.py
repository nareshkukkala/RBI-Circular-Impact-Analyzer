import csv
from io import BytesIO, StringIO
import json
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from circular_app.delivery import (
    DeliveryError,
    JiraClient,
    JiraConfig,
    correlation_marker,
    csv_export,
    jira_config_from_env,
)


class Response(BytesIO):
    pass


class FakeOpener:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        answer = next(self.answers)
        if isinstance(answer, BaseException):
            raise answer
        return Response(json.dumps(answer).encode())


class CsvTests(unittest.TestCase):
    def test_excel_formulas_neutralized_and_multiline_preserved(self):
        data = csv_export([{
            "id": "S-1", "title": " \t=1+2", "description": "Line 1\nLine 2",
            "acceptance_criteria": ["One", "Two"], "source_url": "/sources/10",
            "gap_id": 10, "owner": "@operator",
        }])
        row, = csv.DictReader(StringIO(data.decode()))
        self.assertEqual(row["Summary"], "' \t=1+2")
        self.assertEqual(row["Description"], "Line 1\nLine 2")
        self.assertEqual(row["Acceptance Criteria"], "One\nTwo")
        self.assertEqual(row["Owner"], "'@operator")
        self.assertEqual(row["Source"], "/sources/10")

    def test_mapping_rejects_incomplete_or_duplicated_columns(self):
        with self.assertRaises(DeliveryError):
            csv_export([], {"title": "Task"})
        with self.assertRaises(DeliveryError):
            csv_export([], {"title": "Task", "id": "task"})


class JiraTests(unittest.TestCase):
    def setUp(self):
        self.config = JiraConfig("https://example.atlassian.net", "dev@example.com",
                                 "fixture-secret", "PROJ", "Story")
        self.story = {
            "id": "S-1", "title": "Implement controls", "description": "Validate access.",
            "acceptance_criteria": "Then unauthorized requests are declined",
            "source_url": "/sources/7", "gap_id": "G-2", "due_date": "2027-01-15",
        }
        self.marker = correlation_marker("workspace", "PROJ", self.story["id"])

    def test_gate_requires_positive_enablement_and_official_host(self):
        self.assertIsNone(jira_config_from_env({}))
        self.assertIsNone(jira_config_from_env({"RBI_JIRA_ENABLED": "false"}))
        with self.assertRaises(DeliveryError):
            jira_config_from_env({"RBI_JIRA_ENABLED": "1"})
        for base_url in ("https://example.atlassian.net.evil.example",
                         "http://example.atlassian.net", "https://x@example.atlassian.net",
                         "https://example.atlassian.net:8443",
                         "https://example.atlassian.net/other"):
            with self.subTest(base_url=base_url), self.assertRaises(DeliveryError):
                JiraConfig(base_url, "dev@example.com", "secret", "PROJ", "Story")
        self.assertNotIn(self.config.api_token, repr(self.config))

    def test_preview_detects_missing_or_unmapped_fields(self):
        config = JiraConfig(self.config.base_url, self.config.email, self.config.api_token,
                            self.config.project, self.config.issue_type, ("customfield_123",))
        client = JiraClient(config, FakeOpener())
        with self.assertRaisesRegex(DeliveryError, "customfield_123"):
            client.preview(self.story, self.marker)
        with self.assertRaisesRegex(DeliveryError, "requires a summary"):
            client.preview({**self.story, "title": ""}, self.marker)

    def test_configured_custom_fields_are_mapped_and_validated(self):
        env = {
            "RBI_JIRA_ENABLED": "1",
            "RBI_JIRA_BASE_URL": self.config.base_url,
            "RBI_JIRA_EMAIL": self.config.email,
            "RBI_JIRA_API_TOKEN": self.config.api_token,
            "RBI_JIRA_PROJECT": self.config.project,
            "RBI_JIRA_ISSUE_TYPE": self.config.issue_type,
            "RBI_JIRA_REQUIRED_FIELDS": "customfield_123",
            "RBI_JIRA_FIELD_MAPPING": json.dumps({"customfield_123": "owner"}),
        }
        config = jira_config_from_env(env)
        payload = JiraClient(config, FakeOpener()).preview({**self.story, "owner": "Payments"}, self.marker)
        self.assertEqual(payload["fields"]["customfield_123"], "Payments")
        with self.assertRaisesRegex(DeliveryError, "values for mapped fields"):
            JiraClient(config, FakeOpener()).preview(self.story, self.marker)
        for mapping in ({"summary": "owner"}, {"customfield_123": "unknown"}, {"customfield_x": "owner"}):
            bad = {**env, "RBI_JIRA_FIELD_MAPPING": json.dumps(mapping)}
            with self.subTest(mapping=mapping), self.assertRaises(DeliveryError):
                jira_config_from_env(bad)

        malformed = {**env, "RBI_JIRA_FIELD_MAPPING": json.dumps({"customfield_123": ["owner"]})}
        with self.assertRaises(DeliveryError):
            jira_config_from_env(malformed)

    def test_success_and_reconciliation_use_fixed_endpoints(self):
        opener = FakeOpener({"key": "PROJ-1"}, {
            "isLast": True, "issues": [{"key": "PROJ-1", "fields": {
                "labels": [self.marker], "project": {"key": "PROJ"}, "issuetype": {"name": "Story"},
            }}],
        })
        client = JiraClient(self.config, opener)
        self.assertEqual(client.create(self.story, self.marker).url,
                         "https://example.atlassian.net/browse/PROJ-1")
        post = opener.requests[0][0]
        self.assertEqual(post.get_method(), "POST")
        self.assertEqual(urlsplit(post.full_url).path, "/rest/api/3/issue")
        self.assertEqual(json.loads(post.data)["fields"]["labels"], [self.marker])
        self.assertEqual(client.lookup(self.marker).status, "created")
        get = opener.requests[1][0]
        self.assertEqual(get.get_method(), "GET")
        self.assertEqual(urlsplit(get.full_url).path, "/rest/api/3/search/jql")
        self.assertIn(self.marker, parse_qs(urlsplit(get.full_url).query)["jql"][0])
        self.assertNotIn(self.config.api_token, post.full_url)

    def test_create_payload_sends_exact_preview_without_rebuilding_story(self):
        opener = FakeOpener({"key": "PROJ-2"})
        client = JiraClient(self.config, opener)
        payload = {"fields": {"summary": "Approved summary", "labels": [self.marker], "customfield_123": "typed"}}
        outcome = client.create_payload(payload, self.marker)
        self.assertEqual(outcome.status, "created")
        self.assertEqual(json.loads(opener.requests[0][0].data), payload)
        self.assertEqual(urlsplit(opener.requests[0][0].full_url).path, "/rest/api/3/issue")

    def test_distinguishes_rejection_timeout_and_empty_search(self):
        def error(status):
            return HTTPError("https://example.atlassian.net/rest/api/3/issue",
                             status, "fixture error", {}, BytesIO(b"response"))
        opener = FakeOpener(error(400), error(429), TimeoutError(), {
            "issues": [], "isLast": True,
        }, {"issues": [{"key": "PROJ-1", "fields": {
            "labels": [self.marker], "project": {"key": "PROJ"}, "issuetype": {"name": "Story"},
        }}], "nextPageToken": "more", "isLast": False})
        client = JiraClient(self.config, opener)
        self.assertEqual(client.create(self.story, self.marker).status, "failed")
        self.assertEqual(client.create(self.story, self.marker).status, "uncertain")
        self.assertEqual(client.create(self.story, self.marker).status, "uncertain")
        self.assertEqual(client.lookup(self.marker).status, "not_found")
        self.assertEqual(client.lookup(self.marker).status, "uncertain")
        self.assertEqual(len(opener.requests), 5)
