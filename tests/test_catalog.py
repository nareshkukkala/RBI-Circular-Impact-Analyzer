from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from circular_app.catalog import Catalog
from circular_app.sources import IntakeError, Store


class CatalogTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.catalog = Catalog(Store(Path(directory.name) / "test.sqlite3"))
        self.profile = {"entity": "Acme payments", "product": "UPI", "owner": "Ada",
                        "classification": "Payment provider", "role": "Issuer"}

    def test_profile_versions_do_not_replace_existing_facts(self):
        first = self.catalog.save("profile", self.profile, "analyst")
        updated = self.catalog.save("profile", {**self.profile, "role": "Acquirer"},
                                    "analyst", first["id"], first["version"])
        self.assertEqual(updated["version"], 2)
        self.assertEqual(self.catalog.get("profile", first["id"], 1)["data"]["role"], "Issuer")
        self.assertEqual(self.catalog.list("profile"), [updated])
        self.assertEqual(self.catalog.history("profile", first["id"]), [updated, first])
        with self.assertRaisesRegex(IntakeError, "changed"):
            self.catalog.save("profile", self.profile, "analyst", first["id"], first["version"])

    def test_markdown_baseline_indexes_sections_and_inventory(self):
        baseline = self.catalog.save("baseline", {
            "product": "UPI", "owner": "Anya", "name": "Reference store",
            "format": "markdown", "document": "# Overview\nOverview text\n## Exports\nExport CSV\n",
            "features": "CSV export\nReference storage\nCSV export",
        }, "product")
        data = baseline["data"]
        self.assertEqual(data["features"], ["CSV export", "Reference storage"])
        self.assertEqual(data["sections"], [
            {"label": "Overview", "line": 1, "level": 1},
            {"label": "Exports", "line": 3, "level": 2},
        ])
        self.assertIn("Export CSV", data["text"])

    def test_pdf_baseline_keeps_page_locations_and_original(self):
        with patch("circular_app.catalog.read_pdf", return_value={
            "pages": ["Introduction", "", "Implementation"], "totalPages": 3, "ocrPages": [3],
        }):
            baseline = self.catalog.save("baseline", {
                "name": "Policy", "product": "UPI", "owner": "Anya", "format": "pdf",
                "document": b"%PDF-1.4\nfixture",
            }, "analyst")
        data = baseline["data"]
        self.assertEqual([section["page"] for section in data["sections"]], [1, 2, 3])
        self.assertIn("Partial extraction", data["parse_status"])
        self.assertIn("Implementation", data["text"])
        self.assertEqual(self.catalog.original("baseline", baseline["id"], baseline["version"]),
                         b"%PDF-1.4\nfixture")

    def test_manual_inventory_can_be_pinned_without_a_document(self):
        baseline = self.catalog.save("baseline", {
            "name": "Manual baseline", "product": "UPI", "owner": "Ada",
            "format": "manual", "features": "Reference storage\nIncident response process",
        }, "analyst")
        self.assertEqual(baseline["data"]["parse_status"], "Manual inventory")
        self.assertEqual(baseline["data"]["text"], "Reference storage\nIncident response process")

    def test_catalog_rejects_unauthorized_changes_and_blank_baseline(self):
        with self.assertRaisesRegex(IntakeError, "role"):
            self.catalog.save("profile", self.profile, "compliance")
        with self.assertRaisesRegex(IntakeError, "readable text"):
            self.catalog.save("baseline", {
                "name": "Policy", "product": "UPI", "owner": "Anya", "format": "markdown",
                "document": "   ",
            }, "analyst")
