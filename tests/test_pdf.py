import json
import shutil
import subprocess
import unittest
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from circular_app.pdf import (
    first_page_metadata, format_pdf_pages, parse_worker_result, pdf_page_sections,
    poppler_text, render_with_poppler,
)
from circular_app.sources import MAX_BYTES


class PdfReviewTests(unittest.TestCase):
    def test_format_preserves_original_page_numbers_and_reports_gaps(self):
        result = {
            "pages": ["Requirement", "", "Page 4 — Extracted text\nSource-authored marker"],
            "totalPages": 4, "ocrPages": [1], "truncatedPages": [3],
        }
        text, status = format_pdf_pages(result)
        self.assertEqual(status, "Partial extraction · 2/4 pages · 1 OCR · 1 truncated")
        pages = list(pdf_page_sections(text))
        self.assertEqual([page[0] for page in pages], [1, 2, 3])
        self.assertEqual(pages[0], (1, "OCR (verify against original)", "Requirement"))
        self.assertEqual(pages[1], (2, "No readable text", ""))
        self.assertIn("Source-authored marker", pages[2][2])

    def test_empty_pdf_remains_retryable(self):
        text, status = format_pdf_pages({"pages": [""], "totalPages": 1, "ocrPages": []})
        self.assertEqual(text, "")
        self.assertEqual(status, "No readable text · 0/1 pages")

    def test_worker_payload_rejects_invalid_page_reference(self):
        with self.assertRaisesRegex(ValueError, "invalid extraction result"):
            parse_worker_result(json.dumps({"pages": ["text"], "totalPages": 1, "ocrPages": [2]}))

    def test_worker_and_pdf_direct_boundaries_reject_oversized_or_malformed_input(self):
        with self.assertRaisesRegex(ValueError, "exceeds 8 MiB"):
            from circular_app.pdf import read_pdf
            read_pdf(b"%PDF-" + b"x" * MAX_BYTES)
        with self.assertRaisesRegex(ValueError, "malformed"):
            from circular_app.pdf import read_pdf
            read_pdf("not-bytes")

    def test_metadata_rejects_dates_without_known_months(self):
        self.assertEqual(first_page_metadata("Subject: Clause review\nDate: 4 Something 2026"),
                         ("Clause review", None, None))
        self.assertEqual(
            first_page_metadata("Circular No.: NPCI/UPI/OC/242/2026-27\nDate: 20 November 2026"),
            (None, "NPCI/UPI/OC/242/2026-27", "20 November 2026"),
        )

    def test_poppler_render_failure_preserves_existing_text_and_later_page(self):
        result = {"pages": ["old text", "", ""], "totalPages": 3, "ocrPages": []}

        def render(command, **_):
            index = command[command.index("-f") + 1]
            if index == "2":
                raise subprocess.CalledProcessError(1, command)
            Path(command[-1] + ".png").write_bytes(b"image")

        fallback = {"pages": ["new text"], "totalPages": 1, "ocrPages": [1]}
        with (patch("circular_app.pdf.subprocess.run", side_effect=render),
              patch("circular_app.pdf.run_ocr", return_value=SimpleNamespace(stdout=json.dumps(fallback)))):
            updated = render_with_poppler("pdftoppm", ["swift", "worker"], b"%PDF-",
                                          result, monotonic() + 120)
        self.assertEqual(updated["pages"], ["old text", "", "new text"])
        self.assertEqual(updated["ocrPages"], [3])

    def test_tesseract_reads_pages_that_vision_could_not_recognize(self):
        result = {"pages": [""], "totalPages": 1, "ocrPages": []}

        def render(command, **_):
            Path(command[-1] + ".png").write_bytes(b"image")

        empty_vision = {"pages": [""], "totalPages": 1, "ocrPages": []}
        responses = [SimpleNamespace(stdout=json.dumps(empty_vision)),
                     SimpleNamespace(stdout=b"Rendered clause")]
        with (patch("circular_app.pdf.subprocess.run", side_effect=render),
              patch("circular_app.pdf.run_ocr", side_effect=responses) as ocr):
            updated = render_with_poppler("pdftoppm", ["swift", "worker"], b"%PDF-",
                                          result, monotonic() + 120, "tesseract")
        self.assertEqual(updated["pages"], ["Rendered clause"])
        self.assertEqual(updated["ocrPages"], [1])
        self.assertEqual(ocr.call_args.args[0][0], "tesseract")

    @unittest.skipUnless(shutil.which("pdfinfo") and shutil.which("pdftotext"), "Poppler not installed")
    def test_embedded_text_fallback_extracts_real_pdf(self):
        stream = b"BT /F1 12 Tf 25 50 Td (Source clause fixture) Tj ET"
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
        ]
        data = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for index, obj in enumerate(objects, 1):
            offsets.append(len(data))
            data.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
        xref = len(data)
        data.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
        for offset in offsets[1:]:
            data.extend(f"{offset:010d} 00000 n \n".encode())
        data.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
        parsed = poppler_text(bytes(data), monotonic() + 30)
        self.assertEqual(parsed["totalPages"], 1)
        self.assertIn("Source clause fixture", parsed["pages"][0])
        self.assertEqual(parsed["ocrPages"], [])
