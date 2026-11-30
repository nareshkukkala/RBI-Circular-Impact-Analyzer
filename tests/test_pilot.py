from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from circular_app.pilot import Pilot
from circular_app.sources import IntakeError, Store


class PilotTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.pilot = Pilot(Store(Path(directory.name) / "test.sqlite"))

    def record(self, metric, benchmark, **values):
        fields = {"metric": metric, "benchmark": benchmark, "segment": "lending", **values}
        return self.pilot.record(fields, "compliance")

    def test_rates_use_summed_denominators_and_segment_dimensions(self):
        self.record("citation_correctness", "batch-a", issuer="RBI", numerator="9", denominator="10",
                    source_excerpt="not collected")
        self.record("citation_correctness", "batch-b", issuer="NPCI", segment="payments",
                    numerator="1", denominator="2")
        result = self.pilot.scorecard()
        self.assertEqual(result["overall"]["citation_correctness"]["denominator"], 12)
        self.assertEqual(result["overall"]["citation_correctness"]["numerator"], 10)
        self.assertEqual(result["segments"]["payments"]["citation_correctness"]["percent"], 50)
        self.assertEqual(result["dimensions"]["issuer"]["RBI"]["citation_correctness"]["percent"], 90)
        self.assertTrue(all("source_excerpt" not in row for row in self.pilot.entries()))

    def test_time_compares_medians_and_evaluates_only_eligible_document_sizes(self):
        for case, manual, assisted in (("case-a", "100", "60"), ("case-b", "200", "100")):
            self.record("active_time", case, manual_seconds=manual, assisted_seconds=assisted)
        for case, assisted, pages, quality in (("case-a", "250", "25", "text"),
                                                ("case-b", "300", "1", "text"),
                                                ("case-c", "900", "40", "text"),
                                                ("case-d", "900", "20", "scan")):
            self.record("first_draft_seconds", case, assisted_seconds=assisted,
                        source_pages=pages, baseline_pages="120", quality=quality)
        summary = self.pilot.scorecard()["overall"]
        self.assertAlmostEqual(summary["active_time"]["reduction_percent"], 46.6666667)
        self.assertEqual(summary["first_draft_seconds"]["eligible_cases"], 2)
        self.assertEqual(summary["first_draft_seconds"]["p95_seconds"], 300)
        self.assertTrue(summary["first_draft_seconds"]["meets_proposed_target"])

    def test_blocker_details_do_not_double_count_total(self):
        for blocker, blocked in (("", "3"), ("profile", "1"), ("approval", "2")):
            self.record("blocked", "case-a", blocker=blocker, numerator=blocked, denominator="10")
        result = self.pilot.scorecard()["overall"]["blocked"]
        self.assertEqual(result["percent"], 30)
        self.assertEqual(result["reasons"]["profile"]["percent"], 10)
        self.assertEqual(result["reasons"]["approval"]["denominator"], 10)

    def test_invalid_values_roles_and_duplicate_are_rejected(self):
        values = {"numerator": "1", "denominator": "3"}
        self.record("activation", "case", **values)
        with self.assertRaises(IntakeError):
            self.record("activation", "case", **values)
        with self.assertRaises(IntakeError):
            self.record("activation", "case2", numerator="4", denominator="3")
        with self.assertRaises(IntakeError):
            self.record("elapsed_time", "case2", manual_seconds="20", assisted_seconds="NaN")
        with self.assertRaises(IntakeError):
            self.pilot.record({"benchmark": "case2", "segment": "lending", "metric": "activation", **values},
                              "analyst")
