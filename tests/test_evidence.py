import unittest

from circular_app.evidence import (
    anchor_supported,
    applicability,
    evidence_state,
    extract_dates,
    extract_references,
    propose,
    resolve_anchor,
    validate_gap,
)


class EvidenceTests(unittest.TestCase):
    def test_proposals_are_pinned_and_never_approved(self):
        text = (
            "Page 2 — Extracted text\nBackground paragraph.\n\n"
            "The PSP Bank must file a report by 1 December 2026 when notified, unless exempt. "
            "The merchant shall retain receipts."
        )
        first, second = propose(text)
        self.assertEqual(first["actor"], "The PSP Bank")
        self.assertEqual(first["date"], "1 December 2026")
        self.assertIn("Page 2", first["locator"])
        self.assertEqual(first["exception"], "unless exempt")
        self.assertTrue(first["condition"].startswith("when notified"))
        self.assertEqual(second["state"], "Needs review")
        self.assertEqual(first, propose(text)[0])
        self.assertTrue(anchor_supported(text, first["quote"]))
        self.assertFalse(anchor_supported(text, "The PSP Bank must file a report by 2 December 2026."))

    def test_dates_do_not_invent_calendar_targets(self):
        dates = extract_dates(
            "Published on 30 November 2026. Effective December 5, 2026. "
            "Report within 30 calendar days after receiving notice. Implementation is required within 5 days."
        )
        self.assertEqual([item["kind"] for item in dates], ["publication", "effective", "reporting", "implementation"])
        self.assertIsNone(dates[2]["value"])
        self.assertEqual(dates[2]["trigger"], "receiving notice")
        self.assertIsNone(dates[3]["trigger"])

    def test_reference_needs_review(self):
        references = extract_references("This circular supersedes RBI/2025-26/33. See Annexure II.")
        self.assertEqual(references[0]["relation"], "Supersedes")
        self.assertEqual(references[0]["reference"], "RBI/2025-26/33")
        self.assertEqual(references[1]["reference"], "Annexure II")
        self.assertEqual(references[1]["state"], "Needs review")

    def test_missing_or_ambiguous_scope_remains_in_review(self):
        profile = {"entity": "Example Bank", "product": "UPI", "role": "PSP Bank"}
        candidate = propose("The PSP Bank must file a report when requested.")[0]
        self.assertEqual(applicability(profile, candidate)["state"], "Conditionally applicable")
        self.assertEqual(applicability({"entity": "Example Bank"}, candidate)["state"], "Needs review")
        self.assertEqual(applicability(profile, propose("The merchant must inform the PSP Bank.")[0])["state"], "Needs review")
        self.assertEqual(applicability(profile, propose("The PSP Bank must file the report unless exempt.")[0])["state"], "Needs review")

    def test_anchor_identity_rejects_overlaps_and_keeps_pinned_text_offset(self):
        ambiguous = resolve_anchor("aaa", "aa", "parse_" + "a" * 32)
        self.assertFalse(ambiguous["valid"])
        self.assertEqual(ambiguous["code"], "anchor_ambiguous")
        resolved = resolve_anchor("prefix\n\nquote", "quote", "parse_" + "b" * 32)
        self.assertTrue(resolved["valid"])
        self.assertEqual(resolved["offset"], 8)

    def test_gap_and_verification_are_separate(self):
        validate_gap("Covered in baseline", "Page 2", "Test specification", "Same workflow")
        with self.assertRaises(ValueError):
            validate_gap("Not applicable", "Page 2", "", "Excluded")
        with self.assertRaises(ValueError):
            validate_gap("Covered in baseline", "Page 2", "", "Same workflow")
        self.assertEqual(evidence_state([]), "Unverified")
        self.assertEqual(evidence_state([{"decision": "Pending"}]), "Evidence under review")
        self.assertEqual(evidence_state([{"decision": "Accepted"}]), "Verified")
