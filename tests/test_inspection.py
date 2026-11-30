import unittest

from circular_app.inspection import source_view


class SourceInspectionTest(unittest.TestCase):
    def test_annexure_references_show_heading_match_and_unconfirmed_quote(self):
        text = ("The circular refers to Annexure A for required fields.\n\n"
                "Page 3 — Extracted text\nAnnexure A\nField list\n\n"
                "Please also refer to Annexure B for the format.")
        view = source_view({"id": 9, "content_type": "application/pdf",
                            "parse_status": "Text available", "body_text": text})
        self.assertIn("Annexure A", view)
        self.assertIn("Located in extracted text", view)
        self.assertIn("Page 3, line 4", view)
        self.assertIn("Annexure B", view)
        self.assertIn("Not located in extracted text", view)
        self.assertIn("refer to Annexure B for the format", view)
        self.assertIn('Open original page 3', view)

    def test_annexure_reference_is_unique_and_unsafe_quote_is_escaped(self):
        text = ("Refer to Annexure A. Refer again to Annexure A.\n\n"
                "Refer to Annexure B <script>alert(1)</script>.")
        view = source_view({"id": 10, "content_type": "text/html",
                            "parse_status": "Text available", "body_text": text})
        self.assertEqual(view.count("Not located in extracted text"), 2)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", view)
        self.assertNotIn("<script>", view)

    def test_pdf_preserves_original_page_navigation_and_missing_text_warning(self):
        view = source_view({
            "id": 42,
            "content_type": "application/pdf",
            "parse_status": "Partial extraction · 1/2 pages",
            "body_text": "Page 1 — Extracted text\n<script>untrusted</script>\n\nPage 2 — No readable text",
        })
        self.assertIn('sandbox src="/sources/42/preview#page=1"', view)
        self.assertIn('href="/sources/42/original"', view)
        self.assertIn('href="#page-2"', view)
        self.assertIn('href="/sources/42/preview#page=2"', view)
        self.assertIn('id="page-2"', view)
        self.assertIn("Check the original page", view)
        self.assertIn("Review missing text", view)
        self.assertIn("&lt;script&gt;untrusted&lt;/script&gt;", view)
        self.assertNotIn("<script>", view)

    def test_truncated_page_keeps_annexure_page_locator_and_ambiguous_heading_stays_unconfirmed(self):
        text = (
            "Page 4 — Text truncated\nRefer to Annexure A.\n\n"
            "Page 5 — Extracted text\nAnnexure A\n\n"
            "Page 6 — Extracted text\nAnnexure A\n"
        )
        view = source_view({
            "id": 43, "content_type": "application/pdf",
            "parse_status": "Partial extraction · 3/6 pages · 1 truncated",
            "body_text": text,
        })
        self.assertIn("Page 4, line 2", view)
        self.assertIn("Unconfirmed: ambiguous extracted headings", view)
        self.assertIn("Page 5, line 5", view)
        self.assertIn("Page 6, line 8", view)
        self.assertNotIn("Located in extracted text", view)

    def test_html_is_downloadable_and_text_locator_labels_are_escaped(self):
        view = source_view({
            "id": 2,
            "content_type": "text/html",
            "parse_status": "Text available",
            "body_text": "Section 2: <script>Heading</script>\nSome ordinary text\nTable 3: Records",
        })
        self.assertIn('href="/sources/2/original"', view)
        self.assertIn('href="#section-1"', view)
        self.assertIn('id="section-2"', view)
        self.assertIn("&lt;script&gt;Heading&lt;/script&gt;", view)
        self.assertNotIn("<iframe", view)
        self.assertNotIn("<script>", view)

    def test_pending_pdf_has_original_preview_and_no_text_status(self):
        view = source_view({
            "id": 3, "content_type": "application/pdf", "parse_status": "PDF extraction pending",
            "body_text": "",
        })
        self.assertIn("No extracted text is available", view)
        self.assertIn('href="/sources/3/preview"', view)
