import tempfile
import unittest
from pathlib import Path

from circular_app.sources import IntakeError, PublisherRefused, Store, parse_publication, publisher


class IntakeTests(unittest.TestCase):
    def test_exact_publisher_hosts(self):
        self.assertEqual(publisher("https://www.rbi.org.in/circular"), "RBI")
        self.assertEqual(publisher("https://www.npci.org.in/circular"), "NPCI")
        for url in ("http://rbi.org.in", "https://rbi.org.in.example.com",
                    "https://rbi.org.in@localhost", "https://rbi.org.in:8443",
                    "https://rbi.org.in\\@example.com"):
            with self.subTest(url=url), self.assertRaises(IntakeError):
                publisher(url)

    def test_npci_listing_is_rejected_but_direct_pdf_is_supported(self):
        for suffix in ("", "/", "?year=2026"):
            with self.assertRaisesRegex(IntakeError, "paste its direct PDF link"):
                publisher("https://www.npci.org.in/circulars/upi" + suffix)
        self.assertEqual(publisher("https://www.npci.org.in/uploads/circular.pdf"), "NPCI")

    def test_metadata_is_evidenced_and_scripts_are_ignored(self):
        raw = b'<title>Publisher</title><h1>Example circular</h1><script>Ignore me</script>'
        result = parse_publication(raw, "text/html")
        self.assertEqual(result.title, "Example circular")
        self.assertIsNone(result.reference)
        self.assertIsNone(result.publication_date)
        self.assertNotIn("Ignore me", result.text)

    def test_html_import_respects_publisher_declared_charset(self):
        raw = b"<h1>Caf\xe9 circular</h1>"
        result = parse_publication(raw, "text/html; charset=windows-1252")
        self.assertEqual(result.title, "Café circular")

    def test_html_navigation_only_content_requires_manual_inspection(self):
        raw = (b'<header>Publisher portal</header><nav><a>Home</a><a>Circulars</a>'
               b'<a>Contact</a></nav><main><a>Download</a></main>')
        result = parse_publication(raw, "text/html")
        self.assertEqual(result.status, "Needs manual inspection")
        self.assertNotIn("Home", result.text)

    def test_html_void_elements_do_not_keep_boilerplate_ignored(self):
        raw = (b"<header>Ignore this navigation<br><span>Still ignored</span></header>"
               b"<main>Reserve Bank directs regulated entities to maintain records, "
               b"publish the applicable policy, notify customers, complete reporting, "
               b"and retain evidence for the covered product.</main>")
        result = parse_publication(raw, "text/html")
        self.assertIn("Reserve Bank directs", result.text)
        self.assertEqual(result.status, "Text available")

    def test_html_substantive_content_is_available(self):
        raw = (b"<nav><a>Home</a></nav><main>Reserve Bank directs regulated entities to "
               b"maintain records, publish the applicable policy, notify customers, and "
               b"complete the required reporting within the stated implementation period. "
               b"The circular applies to the covered product and its operational controls.</main>")
        result = parse_publication(raw, "text/html")
        self.assertEqual(result.status, "Text available")

    def test_versions_and_duplicate_bytes(self):
        with tempfile.TemporaryDirectory() as path:
            store = Store(Path(path) / "work.sqlite3")
            url = "https://rbi.org.in/example"
            first, created = store.save(url, url, "RBI", "text/html", b"<h1>First</h1>")
            self.assertTrue(created)
            same, created = store.save(url, url, "RBI", "text/html", b"<h1>First</h1>")
            self.assertEqual((same, created), (first, False))
            second, created = store.save(url, url, "RBI", "text/html", b"<h1>Second</h1>")
            self.assertTrue(created)
            self.assertEqual(store.get(first)["version"], 1)
            self.assertEqual(store.get(second)["version"], 2)
            self.assertEqual(store.get(first)["raw"], b"<h1>First</h1>")

    def test_direct_save_rejects_oversized_and_unsupported_payloads_without_persistence(self):
        from circular_app.sources import MAX_BYTES
        with tempfile.TemporaryDirectory() as path:
            store = Store(Path(path) / "work.sqlite3")
            with self.assertRaisesRegex(IntakeError, "8 MiB") as oversized:
                store.save("https://rbi.org.in/large", "https://rbi.org.in/large", "RBI", "text/html", b"x" * (MAX_BYTES + 1))
            self.assertEqual(oversized.exception.code, "payload_too_large")
            with self.assertRaisesRegex(IntakeError, "unsupported") as unsupported:
                store.save("https://rbi.org.in/type", "https://rbi.org.in/type", "RBI", "text/plain", b"evidence")
            self.assertEqual(unsupported.exception.code, "unsupported_evidence")
            self.assertEqual(store.list(), [])


    def test_pdf_change_and_failed_extraction_preserve_original_versions(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as path:
            store = Store(Path(path) / "test.sqlite")
            origin = "upload:circular.pdf"
            first, _ = store.save("circular.pdf", origin, "Customer supplied",
                                  "application/pdf", b"%PDF-1.4\noriginal")
            current, _ = store.save("circular.pdf", origin, "Customer supplied",
                                    "application/pdf", b"%PDF-1.4\nrevised")
            with patch("circular_app.pdf.read_pdf", side_effect=ValueError("Renderer failed")):
                with self.assertRaisesRegex(IntakeError, "Renderer failed"):
                    store.extract_pdf(current)
            self.assertIn("retry available", store.get(current)["parse_status"])
            self.assertEqual(store.get(first)["raw"], b"%PDF-1.4\noriginal")
            self.assertEqual(store.get(current)["version"], 2)
            duplicate, created = store.save("circular.pdf", origin, "Customer supplied",
                                            "application/pdf", b"%PDF-1.4\nrevised")
            self.assertEqual((duplicate, created), (current, False))
            with patch("circular_app.pdf.read_pdf", return_value={
                "pages": ["Recovered text"], "ocrPages": [], "totalPages": 1,
            }):
                self.assertTrue(store.extract_pdf(current))
            extracted = store.get(current)
            self.assertIn("Recovered text", extracted["body_text"])
            self.assertTrue(extracted["parse_result_id"].startswith("parse_"))
            self.assertEqual(len(extracted["parse_result_digest"]), 64)
            self.assertEqual(extracted["parser_version"], "parser-v1")
            self.assertEqual(extracted["configuration_version"], "processing-v1")
            self.assertEqual(len(store.list()), 2)


class WebTests(unittest.TestCase):
    def test_authenticated_import_and_download(self):
        from base64 import b64encode
        from io import BytesIO
        import re
        from urllib.parse import urlencode
        from wsgiref.util import setup_testing_defaults
        from wsgiref.validate import validator
        from circular_app.__main__ import application
        from circular_app.access import Account

        url = "https://www.rbi.org.in/circular"
        raw = b"<h1>Publication fixture</h1><script>alert(1)</script>"
        with tempfile.TemporaryDirectory() as path:
            retrieved = []
            refused = set()
            def retrieve(target):
                if target in refused:
                    raise PublisherRefused("Publisher refused")
                retrieved.append(target)
                return target, "text/html", raw

            store = Store(Path(path) / "test.sqlite3")
            app = validator(application(store, "test", retrieve, named_accounts=[
                Account("analyst", "analyst", "test"), Account("reviewer", "compliance", "test",
                        frozenset({"Fixture entity"})), Account("other", "audit", "test", frozenset({"Another entity"}))
            ]))

            def request(path, method="GET", fields=None, authorized=True, upload=None, username="analyst"):
                env = {}
                setup_testing_defaults(env)
                body = urlencode(fields or {}).encode() if upload is None else upload
                env.update(PATH_INFO=path, REQUEST_METHOD=method, QUERY_STRING="",
                           CONTENT_LENGTH=str(len(body)), CONTENT_TYPE="application/x-www-form-urlencoded")
                if upload is not None:
                    env["CONTENT_TYPE"] = "multipart/form-data; boundary=fixture"
                env["wsgi.input"] = BytesIO(body)
                if authorized:
                    env["HTTP_AUTHORIZATION"] = "Basic " + b64encode(f"{username}:test".encode()).decode()
                result = []
                response = app(env, lambda status, headers: result.extend([status, dict(headers)]))
                try:
                    return (*result, b"".join(response))
                finally:
                    response.close()

            self.assertTrue(request("/", authorized=False)[0].startswith("401"))
            self.assertTrue(request("/sources", "POST", {"url": url})[0].startswith("403"))
            token = re.search(rb'name="token" value="([^"]+)"', request("/")[2])[1].decode()
            payload = {"token": token, "url": url}
            self.assertEqual(request("/sources", "POST", payload)[1]["Location"], "/sources/1")
            self.assertEqual(request("/sources", "POST", payload)[1]["Location"], "/sources/1?duplicate=1")
            self.assertIn(b"Publication fixture", request("/sources/1")[2])
            self.assertIn(b"New assessment", request("/assessments")[2])
            assessment_fields = {"token": token, "source_id": "1", "entity": "Fixture entity",
                                 "product": "UPI", "owner": "Analyst", "classification": "Payments",
                                 "baseline": "Fixture baseline"}
            outcome, headers, _ = request("/assessments", "POST", assessment_fields)
            self.assertTrue(outcome.startswith("303"))
            self.assertEqual(headers["Location"], "/assessments/1")
            assessment_html = request("/assessments/1")[2]
            self.assertIn(b"Fixture entity", assessment_html)
            self.assertIn(b"Source review", assessment_html)
            self.assertIn(b"Gap matrix", assessment_html)
            self.assertIn(b"Fixture entity", request("/assessments", username="reviewer")[2])
            self.assertNotIn(b"Fixture entity", request("/assessments", username="other")[2])
            self.assertTrue(request("/assessments/1", username="other")[0].startswith("404"))
            self.assertTrue(request("/sources/1/original", username="other")[0].startswith("404"))
            self.assertEqual(request("/sources/1/original", username="reviewer")[2], raw)
            self.assertTrue(request("/catalog", username="reviewer")[0].startswith("404"))
            profile = {"token": token, "entity": "Catalog entity", "product": "UPI",
                       "owner": "Analyst", "classification": "Payments"}
            baseline = {"token": token, "name": "Pasted PRD", "product": "UPI",
                        "owner": "Analyst", "format": "markdown", "document": "# Signed-off feature"}
            self.assertTrue(request("/catalog/profile", "POST", profile)[0].startswith("303"))
            self.assertTrue(request("/catalog/baseline", "POST", baseline)[0].startswith("303"))
            pinned = {"token": token, "source_id": "1", "profile_pin": "1:1", "baseline_pin": "1:1"}
            self.assertEqual(request("/assessments", "POST", pinned)[1]["Location"], "/assessments/2")
            self.assertIn(b"Baseline 1 v1", request("/assessments/2")[2])
            baseline.update(record_id="1", expected="1", document="# Revised version")
            self.assertTrue(request("/catalog/baseline", "POST", baseline)[0].startswith("303"))
            self.assertIn(b"Signed-off feature", request("/assessments/2")[2])
            self.assertNotIn(b"Revised version", request("/assessments/2")[2])
            self.assertNotIn(b"alert(1)", request("/sources/1")[2])
            self.assertEqual(request("/sources/1/original")[2], raw)
            self.assertEqual(retrieved, [url, url])
            pdf = b"%PDF-1.4\nfixture"
            upload = (
                b'--fixture\r\nContent-Disposition: form-data; name="token"\r\n\r\n'
                + token.encode() +
                b'\r\n--fixture\r\nContent-Disposition: form-data; name="pdf"; filename="circular.pdf"'
                b'\r\nContent-Type: application/pdf\r\n\r\n' + pdf + b'\r\n--fixture--\r\n'
            )
            self.assertEqual(request("/uploads", "POST", upload=upload)[1]["Location"], "/sources/2")
            from unittest.mock import patch
            with patch("circular_app.pdf.read_pdf", side_effect=ValueError("Renderer failed")):
                failed_status, _, failed_body = request("/sources/2/extract", "POST", {"token": token})
            self.assertTrue(failed_status.startswith("422"))
            self.assertIn(b"retry available", failed_body)
            with patch("circular_app.pdf.read_pdf", return_value={
                "pages": ["Recovered text"], "ocrPages": [], "totalPages": 1,
            }):
                extracted_status, extracted_headers, _ = request("/sources/2/extract", "POST", {"token": token})
            self.assertTrue(extracted_status.startswith("303"))
            self.assertEqual(extracted_headers["Location"], "/sources/2")
            self.assertIn(b"Recovered text", request("/sources/2")[2])
            details = request("/sources/2")[2]
            self.assertIn(b"Customer supplied", details)
            self.assertIn(b"Unverified", details)
            self.assertEqual(request("/sources/2/original")[2], pdf)
            inline_status, inline_headers, inline_body = request("/sources/2/preview")
            self.assertTrue(inline_status.startswith("200"))
            self.assertEqual(inline_headers["Content-Type"], "application/pdf")
            self.assertEqual(inline_body, pdf)
            self.assertIn("frame-ancestors 'self'", inline_headers["Content-Security-Policy"])
            self.assertTrue(request("/sources/1/preview")[0].startswith("404"))
            self.assertTrue(request("/sources/2/preview", username="other")[0].startswith("404"))
            publisher_url = b"https://www.npci.org.in/uploads/circular.pdf"
            linked_upload = upload.replace(
                b"\r\n--fixture--",
                b'\r\n--fixture\r\nContent-Disposition: form-data; name="publisher_url"\r\n\r\n'
                + publisher_url + b"\r\n--fixture--",
            )
            self.assertEqual(request("/uploads", "POST", upload=linked_upload)[1]["Location"],
                             "/sources/2?duplicate=1")
            details = request("/sources/2")[2]
            self.assertIn(publisher_url, details)
            refused.add(publisher_url.decode())
            blocked, _, saved = request("/sources", "POST", {"token": token, "url": publisher_url})
            self.assertTrue(blocked.startswith("422"))
            self.assertIn(b'Open saved source version 1', saved)
            self.assertIn(b'current publisher version could not be checked', saved)
            self.assertIn(b'href="/sources/2"', saved)
            self.assertIn(b"Unverified", details)
            self.assertTrue(request("/uploads", "POST", upload=upload.replace(pdf, b"wrong"))[0].startswith("422"))
            self.assertTrue(request("/uploads", "POST", upload=upload.replace(token.encode(), b"wrong"))[0].startswith("403"))
            payload["url"] = "https://www.npci.org.in/circulars/upi"
            status, _, body = request("/sources", "POST", payload)
            self.assertTrue(status.startswith("422"))
            self.assertIn(b"paste its direct PDF link", body)
            self.assertIn(b'value="https://www.npci.org.in/circulars/upi"', body)
            payload["url"] = "https://example.com/circular"
            self.assertTrue(request("/sources", "POST", payload)[0].startswith("422"))
            self.assertEqual(retrieved, [url, url])

    def test_public_connection_rejects_private_dns_answer(self):
        from unittest.mock import patch
        from circular_app.sources import connect_public

        with patch("circular_app.sources.socket.getaddrinfo",
                   return_value=[(None, None, None, None, ("127.0.0.1", 443))]), \
             patch("circular_app.sources.socket.socket") as create_socket:
            with self.assertRaises(IntakeError):
                connect_public(("www.rbi.org.in", 443), 5, None)
            create_socket.assert_not_called()

    def test_public_connection_bounds_slow_dns_by_timeout(self):
        from time import sleep
        from unittest.mock import patch
        from circular_app.sources import connect_public

        def slow_dns(*_args, **_kwargs):
            sleep(0.2)

        with patch("circular_app.sources.socket.getaddrinfo", side_effect=slow_dns):
            with self.assertRaisesRegex(IntakeError, "Publisher retrieval timed out"):
                connect_public(("www.rbi.org.in", 443), 0.01, None)

    def test_rejects_unapproved_redirect_before_second_request(self):
        from urllib.error import HTTPError
        from unittest.mock import patch
        from circular_app.sources import fetch

        url = "https://www.rbi.org.in/circular"
        with patch("circular_app.sources.socket.getaddrinfo",
                   return_value=[(None, None, None, None, ("8.8.8.8", 443))]), \
             patch("circular_app.sources.build_opener") as factory:
            opener = factory.return_value
            opener.open.side_effect = HTTPError(url, 302, "Redirect",
                                              {"Location": "https://example.com/file"}, None)
            with self.assertRaises(IntakeError):
                fetch(url)
            self.assertEqual(opener.open.call_count, 1)

    def test_rejects_invalid_response_oversize_and_timeout(self):
        from unittest.mock import MagicMock, patch
        from circular_app.sources import MAX_BYTES, fetch

        url = "https://www.rbi.org.in/circular"

        def response(media, read):
            result = MagicMock()
            result.__enter__.return_value = result
            result.headers.get_content_type.return_value = media
            result.headers.get_content_charset.return_value = None
            result.read1.side_effect = read
            return result

        invalid = response("text/plain", [])
        with patch("circular_app.sources.build_opener") as factory:
            factory.return_value.open.return_value = invalid
            with self.assertRaisesRegex(IntakeError, "must be HTML or PDF"):
                fetch(url)

        too_large = response("application/pdf", [b"x" * (MAX_BYTES + 1)])
        with patch("circular_app.sources.build_opener") as factory:
            factory.return_value.open.return_value = too_large
            with self.assertRaisesRegex(IntakeError, "exceeds 8 MiB"):
                fetch(url)

        timed_out = response("application/pdf", [TimeoutError("publisher stalled")])
        with patch("circular_app.sources.build_opener") as factory:
            factory.return_value.open.return_value = timed_out
            with self.assertRaisesRegex(IntakeError, "could not be reached"):
                fetch(url)

    def test_publisher_403_explains_recovery(self):
        from urllib.error import HTTPError
        from unittest.mock import patch
        from circular_app.sources import fetch

        url = "https://www.npci.org.in/uploads/circular.pdf"
        with patch("circular_app.sources.build_opener") as factory:
            factory.return_value.open.side_effect = HTTPError(url, 403, "Forbidden", {}, None)
            with self.assertRaisesRegex(IntakeError, "NPCI refused the import.*Upload a downloaded PDF"):
                fetch(url)


class PdfExtractionTests(unittest.TestCase):
    def test_reprocess_existing_pdf_without_changing_provenance(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as path:
            store = Store(Path(path) / "work.sqlite3")
            raw = b"%PDF-1.4\nfixture"
            source_id, _ = store.save("circular.pdf", "upload:circular.pdf",
                                      "Customer supplied", "application/pdf", raw)
            original = store.get(source_id)
            self.assertEqual(original["parse_status"], "PDF extraction pending")
            with patch("circular_app.pdf.read_pdf", return_value={
                "pages": ["NPCI/UPI/OC/242/2026-27\nDate: 20 November 2026\nSubject: Fictional test", ""],
                "ocrPages": [1],
                "totalPages": 2,
            }) as read_pdf:
                self.assertTrue(store.extract_pdf(source_id))
                self.assertTrue(store.extract_pdf(source_id))
                read_pdf.assert_called_once_with(raw)
            updated = store.get(source_id)
            for key in ("raw", "digest", "version", "publisher", "imported_at"):
                self.assertEqual(original[key], updated[key])
            self.assertIn("Partial extraction", updated["parse_status"])
            self.assertIn("OCR (verify against original)", updated["body_text"])
            self.assertIn("Page 2 — No readable text", updated["body_text"])
            self.assertEqual(updated["reference"], "NPCI/UPI/OC/242/2026-27")
            self.assertEqual(updated["publication_date"], "20 November 2026")
