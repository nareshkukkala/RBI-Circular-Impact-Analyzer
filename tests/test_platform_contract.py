"""Validation tests for the Phase 2 production platform contract."""

from pathlib import Path
import unittest


CONTRACT = Path(__file__).parents[1] / "_bmad-output" / "implementation-artifacts" / "platform-contract-phase2.md"


class PlatformContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = CONTRACT.read_text(encoding="utf-8")

    def test_complete_contract_names_each_required_decision_and_verifier(self):
        required_terms = (
            "Hosting", "Region", "Database", "Object storage", "Identity", "Secrets",
            "Queue", "Worker", "WSGI runtime", "TLS ingress", "Owner", "Verification",
            "Environment and data boundaries", "Operational targets and release gates",
        )
        for term in required_terms:
            with self.subTest(term=term):
                self.assertIn(term, self.text)
        self.assertIn("Region | `ap-south-1` (Mumbai)", self.text)
        self.assertIn("Pinned Gunicorn serving `circular_app.wsgi:app`", self.text)
        self.assertIn("No environment may read another environment's", self.text)

    def test_each_contract_summary_row_has_owner_and_verification(self):
        summary = self.text.split("## Contract summary", 1)[1].split("\n\nThe AWS service descriptions", 1)[0]
        rows = [line for line in summary.splitlines() if line.startswith("|")][2:]
        self.assertGreaterEqual(len(rows), 12)
        for row in rows:
            cells = [cell.strip() for cell in row.strip("|").split("|")]
            with self.subTest(row=row):
                self.assertEqual(len(cells), 4)
                self.assertTrue(cells[2])
                self.assertTrue(cells[3])

    def test_provider_gaps_are_explicit_and_scoped(self):
        start = self.text.index("## Provider gaps and blockers")
        end = self.text.index("## Conflict resolution and source authority")
        gaps = self.text[start:end]
        self.assertIn("Hosted OIDC provider", gaps)
        self.assertIn("Exact managed PostgreSQL engine major version", gaps)
        self.assertIn("Customer-specific workspace evidence retention", gaps)
        self.assertIn("Exact AWS service selections", gaps)
        self.assertIn("Blocks", gaps)
        self.assertIn("does not block Story 1.2", gaps)

    def test_conflicting_choices_have_a_source_of_authority(self):
        start = self.text.index("## Conflict resolution and source authority")
        section = self.text[start:]
        self.assertIn("Frozen Story 1.1 intent is authoritative", section)
        self.assertIn("Do not deploy it", section)
        self.assertIn("Unresolved conflicts block", section)


if __name__ == "__main__":
    unittest.main()
