"""Processing health, performance, alert, redaction, and isolation coverage."""

from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from circular_app.access import Account
from circular_app.authorization import AuthorizationDenied, local_context
from circular_app.jobs import DurableJobService, MemoryQueuePublisher
from circular_app.monitoring import DEFAULT_THRESHOLDS, MonitoringError, ProcessingMonitor
from circular_app.pilot import Pilot
from circular_app.sources import Store
from circular_app.telemetry import configure_logging, lifecycle_measurements


class MonitoringTests(unittest.TestCase):
    def workspace(self, root, key=None):
        store = Store(root / "workspace.sqlite3", workspace_key=key)
        context = local_context(store, Account("analyst", "analyst", ""), request_id="monitor-test")
        source_id, _ = store.save(
            "https://rbi.org.in/monitor", "https://rbi.org.in/monitor", "RBI", "text/html",
            b"<p>Payment providers shall report transactions and retain evidence for review.</p>",
            context=context,
        )
        return store, context, source_id

    def test_completed_job_status_and_telemetry_contain_safe_lifecycle_measurements(self):
        with TemporaryDirectory() as temp:
            store, context, source_id = self.workspace(Path(temp))
            publisher = MemoryQueuePublisher()
            stream = StringIO()
            logger = configure_logging()
            logger.handlers[0].stream = stream
            service = DurableJobService(store, publisher=publisher, env={"RBI_ALLOW_LOCAL_WORKER": "1"}, logger=logger)
            status, _ = service.submit(source_id, "extraction", context, idempotency_key="monitor-job")
            with store.connect() as db, db:
                db.execute(
                    "UPDATE durable_job SET queued_at=?, started_at=?, completed_at=?, status='completed', outcome_code='source_text_available' WHERE job_id=?",
                    ("2026-12-02T00:00:00Z", "2026-12-02T00:00:10Z", "2026-12-02T00:01:10Z", status["job_id"]),
                )
                db.execute(
                    "UPDATE durable_job_stage SET started_at=?, completed_at=?, status='completed' WHERE job_id=? AND stage='extraction'",
                    ("2026-12-02T00:00:20Z", "2026-12-02T00:00:50Z", status["job_id"]),
                )
            safe = service.status(status["job_id"], context)
            self.assertEqual(safe["duration_ms"], 60000.0)
            self.assertEqual(safe["stages"][0]["stage_duration_ms"], 30000.0)
            lifecycle = ProcessingMonitor(store).metrics(context=context)["lifecycle"]
            self.assertEqual(lifecycle["queue_delay_p50_ms"], 10000.0)
            self.assertEqual(lifecycle["job_duration_p95_ms"], 60000.0)
            self.assertEqual(lifecycle["stage_duration_p95_ms"], 30000.0)
            service._telemetry("completed", status["job_id"], status["run_id"], "extraction", outcome="completed")
            event = json.loads(stream.getvalue().splitlines()[-1])
            self.assertEqual(event["duration_ms"], 60000.0)
            self.assertEqual(event["stage_duration_ms"], 30000.0)
            self.assertNotIn("source_text", stream.getvalue())
            self.assertNotIn("document", stream.getvalue().lower())

    def test_invalid_timestamps_are_bounded_diagnostics(self):
        result = lifecycle_measurements({"queued_at": "bad", "started_at": None, "completed_at": None})
        self.assertIsNone(result["duration_ms"])
        self.assertEqual(result["measurement_error"], "invalid_job_timestamp")

    def test_scorecard_measures_cohort_and_deduplicates_threshold_alerts(self):
        with TemporaryDirectory() as temp:
            store, context, _ = self.workspace(Path(temp))
            pilot = Pilot(store)
            for benchmark, seconds in (("sample-a", "300"), ("sample-b", "360")):
                pilot.record({
                    "benchmark": benchmark, "segment": "lending", "metric": "first_draft_seconds",
                    "quality": "text", "assisted_seconds": seconds, "source_pages": "10", "baseline_pages": "100",
                }, "compliance", context=context)
            with store.connect() as db, db:
                for index, status in enumerate(("failed", "failed")):
                    db.execute(
                        "INSERT INTO durable_job (job_id,workspace_key,run_id,idempotency_key,request_fingerprint,envelope,entity,stage,source_id,source_version,source_digest,parser_version,model_version,template_version,configuration_version,status,current_stage,progress,retry_count,max_retries,created_at,queued_at,completed_at,failure_code,outcome_code,next_action,correlation_id) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (f"job_{index:032x}", store.workspace_key, f"run_{index:032x}", f"monitor-{index}", "a" * 64,
                         json.dumps({"workspace_key": store.workspace_key, "identity_ref": "local:service", "operation": "monitor"}), "", "extraction", 1, 1, "a" * 64,
                         "parser-v1", "extractive", "obligation-draft-v1", "processing-v1", status, "extraction", 100, 1, 3,
                         "2026-12-02T00:00:00Z", "2026-12-02T00:00:00Z", "2026-12-02T00:01:00Z", "stage_failed", "failed", "manual_review", f"corr-{index}"),
                    )
            monitor = ProcessingMonitor(store)
            report = monitor.scorecard(context=context)
            self.assertTrue(report["metrics"]["draft_performance"]["available"])
            self.assertEqual(report["metrics"]["draft_performance"]["p50_seconds"], 300.0)
            self.assertEqual(report["metrics"]["draft_performance"]["p95_seconds"], 360.0)
            self.assertEqual(report["metrics"]["draft_performance"]["page_count_p50"], 10)
            self.assertEqual(report["metrics"]["draft_performance"]["scan_status"], {"text": 2, "scan": 0, "other": 0})
            self.assertEqual(report["metrics"]["jobs"]["failure_rate_percent"], 100.0)
            self.assertEqual(report["metrics"]["jobs"]["retry_rate_percent"], 100.0)
            self.assertEqual(report["metrics"]["jobs"]["manual_review_rate_percent"], 100.0)
            self.assertTrue(any(alert["metric"] == "failure_rate_percent" for alert in report["alerts"]))
            self.assertTrue(any(alert["metric"] == "retry_rate_percent" for alert in report["alerts"]))
            self.assertTrue(any(alert["metric"] == "draft_p95_seconds" for alert in report["alerts"]))
            again = monitor.scorecard(context=context)
            alert = next(alert for alert in again["alerts"] if alert["metric"] == "draft_p95_seconds")
            self.assertEqual(alert["occurrences"], 2)
            self.assertEqual(report["thresholds"], DEFAULT_THRESHOLDS)

    def test_insufficient_cohort_is_unavailable_and_thresholds_are_not_mutable(self):
        with TemporaryDirectory() as temp:
            store, context, _ = self.workspace(Path(temp))
            Pilot(store).record({
                "benchmark": "one", "segment": "lending", "metric": "first_draft_seconds",
                "quality": "text", "assisted_seconds": "20", "source_pages": "1", "baseline_pages": "1",
            }, "compliance", context=context)
            report = ProcessingMonitor(store).scorecard(context=context)
            self.assertFalse(report["metrics"]["draft_performance"]["available"])
            self.assertEqual(report["metrics"]["draft_performance"]["target_status"], "unavailable")
            pilot_report = Pilot(store).scorecard(context=context)
            self.assertIsNone(pilot_report["overall"]["first_draft_seconds"]["p95_seconds"])
            with self.assertRaises(MonitoringError):
                ProcessingMonitor(store).evaluate(report["metrics"], {"draft_p95_seconds": 1})

    def test_stuck_alert_boundaries_use_documented_severity_and_threshold(self):
        with TemporaryDirectory() as temp:
            store, context, _ = self.workspace(Path(temp))
            metrics = {
                "jobs": {"failure_rate_percent": None, "retry_rate_percent": None,
                         "stuck": [{"age_seconds": 900.0, "correlation_id": "corr-warning"},
                                   {"age_seconds": 1800.0, "correlation_id": "corr-critical"}]},
                "draft_performance": {"p95_seconds": None},
                "lifecycle": {"correlation_id": "monitoring"},
            }
            alerts = ProcessingMonitor(store).evaluate(metrics)
            warning = next(alert for alert in alerts if alert["correlation_id"] == "corr-warning")
            critical = next(alert for alert in alerts if alert["correlation_id"] == "corr-critical")
            self.assertEqual((warning["severity"], warning["threshold"]), ("warning", 900.0))
            self.assertEqual((critical["severity"], critical["threshold"]), ("critical", 1800.0))

    def test_metrics_and_alert_history_are_workspace_scoped(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            store_a, context_a, _ = self.workspace(root, "workspace-a")
            store_b, context_b, _ = self.workspace(root, "workspace-b")
            monitor_a = ProcessingMonitor(store_a)
            monitor_a.scorecard(context=context_a)
            self.assertEqual(ProcessingMonitor(store_b).alerts(context=context_b), [])
            with self.assertRaises(AuthorizationDenied):
                monitor_a.scorecard(context=context_b)


if __name__ == "__main__":
    unittest.main()
