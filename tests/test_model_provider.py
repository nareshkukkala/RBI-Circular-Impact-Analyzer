from io import BytesIO
import json
import unittest
from unittest.mock import Mock

from circular_app.model_provider import ModelError, generate_proposals, local_endpoint


class ModelProviderTests(unittest.TestCase):
    env = {"RBI_MODEL_ENABLED": "1", "RBI_MODEL_NAME": "local-model"}

    def provider(self, rows):
        opener = Mock()
        opener.open.return_value = BytesIO(json.dumps({
            "done": True,
            "response": json.dumps({"obligations": rows}),
        }).encode())
        return opener

    def test_disabled_model_uses_extractive_draft_without_network(self):
        opener = Mock()
        rows = generate_proposals("Banks must retain all records.", {}, opener)
        self.assertTrue(rows)
        opener.open.assert_not_called()

    def test_model_drafts_preserve_provenance_and_unmatched_evidence(self):
        text = "Banks must retain all records."
        opener = self.provider([
            {"quote": text, "action": "Retain records"},
            {"quote": "Banks must share the data.", "action": "Share data"},
            {"quote": text, "action": ""},
        ])
        rows = generate_proposals(text, self.env, opener)
        self.assertTrue(rows[0]["anchor_valid"])
        self.assertEqual(rows[0]["offset"], 0)
        self.assertFalse(rows[1]["anchor_valid"])
        self.assertFalse(rows[2]["anchor_valid"])
        self.assertIn("pinned source", rows[1]["evidence_issue"])
        self.assertTrue(all(row["state"] == "Needs review" for row in rows))
        self.assertEqual(rows[0]["model"], "local-model")
        self.assertTrue(rows[0]["template_version"])
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/generate")
        self.assertEqual(json.loads(json.loads(request.data)["prompt"]), {"publication": text})

    def test_ambiguous_quotation_is_unresolved(self):
        opener = self.provider([{"quote": "Must retain records.", "action": "Retain records"}])
        result, = generate_proposals("Must retain records.\nMust retain records.", self.env, opener)
        self.assertFalse(result["anchor_valid"])
        self.assertIn("more than once", result["evidence_issue"])

    def test_rejects_non_loopback_and_credentialed_endpoints(self):
        for endpoint in ("https://127.0.0.1:11434", "http://example.com:11434",
                         "http://user@127.0.0.1:11434", "http://127.0.0.1:11434/forward",
                         "http://127.0.0.1:11434?x=1"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ModelError):
                local_endpoint(endpoint)
        self.assertEqual(local_endpoint("http://[::1]:11434"), "http://[::1]:11434/api/generate")

    def test_failed_and_truncated_responses_come_back_as_reviewable_errors(self):
        opener = Mock()
        opener.open.return_value = BytesIO(b'{"done":true,"done_reason":"length"}')
        with self.assertRaisesRegex(ModelError, "complete response"):
            generate_proposals("Banks must comply.", self.env, opener)
        opener.open.side_effect = OSError("unavailable")
        with self.assertRaisesRegex(ModelError, "local model did not respond"):
            generate_proposals("Banks must comply.", self.env, opener)

    def test_direct_input_limits_and_anchor_identity_are_typed(self):
        with self.assertRaises(ModelError) as malformed:
            generate_proposals(None, {})
        self.assertEqual(malformed.exception.code, "evidence_malformed")
        with self.assertRaises(ModelError) as oversized:
            generate_proposals("x" * 200_001, {})
        self.assertEqual(oversized.exception.code, "payload_too_large")
        opener = self.provider([{"quote": "Banks must retain all records.", "action": "Retain records"}])
        result, = generate_proposals("Banks must retain all records.", self.env, opener)
        self.assertTrue(result["anchor_id"].startswith("anchor_"))
        self.assertEqual(len(result["anchor_hash"]), 64)

    def test_malformed_structured_output_is_rejected_without_a_candidate(self):
        opener = self.provider([{
            "quote": "Banks must retain all records.",
            "action": "Retain records",
            "execute": "approve and dispatch",
        }])
        with self.assertRaisesRegex(ModelError, "invalid fields") as error:
            generate_proposals("Banks must retain all records.", self.env, opener)
        self.assertEqual(error.exception.code, "evidence_malformed")
