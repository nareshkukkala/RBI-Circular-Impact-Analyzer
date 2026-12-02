"""Operator-recorded pilot telemetry with structured observations and aggregates."""

from collections import defaultdict
from contextlib import closing
from math import ceil, isfinite
import re
from statistics import median

from .sources import IntakeError
from .authorization import require_context


MEASURES = {
    "active_time": {"label": "Active review time", "kind": "paired"},
    "elapsed_time": {"label": "Elapsed review time", "kind": "paired"},
    "first_draft_seconds": {"label": "Time to first draft", "kind": "duration"},
    "retry_rate": {"label": "Processing retry rate", "kind": "rate"},
    "manual_review_rate": {"label": "Processing manual-review rate", "kind": "rate"},
    "critical_recall": {"label": "Critical obligation recall", "kind": "rate"},
    "must_catch_misses": {"label": "Misses in the must-catch set", "kind": "rate"},
    "citation_correctness": {"label": "Citation correctness", "kind": "rate"},
    "applicability_safety": {"label": "Applicability safety", "kind": "rate"},
    "unsupported_in_drafts": {"label": "Unsupported claims in drafts", "kind": "rate"},
    "unsupported_in_approvals": {"label": "Unsupported claims in approved records", "kind": "rate"},
    "unsupported_in_exports": {"label": "Unsupported claims in exports", "kind": "rate"},
    "story_utility": {"label": "Story utility", "kind": "rate"},
    "traceable_handoff": {"label": "Traceable handoff", "kind": "rate"},
    "jira_duplicates": {"label": "Duplicate Jira issues during retry tests", "kind": "rate"},
    "activation": {"label": "Pilot activation", "kind": "rate"},
    "repeat_use": {"label": "Repeat use among eligible workspaces", "kind": "rate"},
    "completion": {"label": "Assessment completion", "kind": "rate"},
    "blocked": {"label": "Blocked assessments", "kind": "rate"},
    "abandoned": {"label": "Abandoned assessments", "kind": "rate"},
    "paid_next_step": {"label": "Sponsors agreeing to a paid next step", "kind": "rate"},
}

BLOCKER_CODES = ("missing_evidence", "missing_dependency", "profile", "approval", "export", "other")
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}")


class Pilot:
    def __init__(self, store):
        self.store = store

    def record(self, fields, actor, identity=None, context=None):
        if actor not in {"compliance", "product"}:
            raise IntakeError("Only Compliance or Product can record pilot observations.")
        require_context(context, self.store, roles={actor})
        benchmark = code(fields, "benchmark")
        segment = code(fields, "segment")
        issuer, quality, track = (code(fields, name, optional=True)
                                  for name in ("issuer", "quality", "track"))
        metric = fields.get("metric", "")
        if metric not in MEASURES:
            raise IntakeError("Choose a supported pilot measure.")
        kind = MEASURES[metric]["kind"]
        blocker = fields.get("blocker", "")
        if blocker and (blocker not in BLOCKER_CODES or metric not in {"blocked", "abandoned"}):
            raise IntakeError("Use a supported blocker code for blocked or abandoned assessments.")

        numerator = denominator = manual = assisted = source_pages = baseline_pages = None
        if kind == "rate":
            numerator = count(fields, "numerator")
            denominator = count(fields, "denominator")
            if not 0 <= numerator <= denominator or denominator == 0:
                raise IntakeError("Use a positive denominator and a numerator between zero and the denominator.")
        else:
            assisted = seconds(fields, "assisted_seconds")
            if kind == "paired":
                manual = seconds(fields, "manual_seconds")
            else:
                source_pages = count(fields, "source_pages")
                baseline_pages = count(fields, "baseline_pages")
                if not source_pages or not baseline_pages:
                    raise IntakeError("Record positive source and baseline page counts.")

        with closing(self.store.connect()) as db, db:
            insert_sql = """
                INSERT OR IGNORE INTO pilot_observation
                    (workspace_key, benchmark, segment, issuer, quality, track, metric, blocker,
                    numerator, denominator, manual_seconds, assisted_seconds, source_pages, baseline_pages, actor)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            if getattr(self.store, "dialect", "sqlite") == "postgres":
                insert_sql += " RETURNING id"
            cursor = db.execute(insert_sql, (self.store.workspace_key, benchmark, segment, issuer, quality, track, metric, blocker,
                                              numerator, denominator, manual, assisted, source_pages, baseline_pages, identity or actor))
            if cursor.rowcount != 1:
                raise IntakeError("This benchmark already has an observation for the selected measure and segment.")
            return cursor.fetchone()[0] if getattr(self.store, "dialect", "sqlite") == "postgres" else cursor.lastrowid

    def entries(self, context=None):
        current = require_context(context, self.store)
        with closing(self.store.connect()) as db:
            rows = [dict(row) for row in db.execute(
                "SELECT * FROM pilot_observation WHERE workspace_key = ? ORDER BY id DESC",
                (self.store.workspace_key,)
            )]
        return rows if current.permits() else []

    def scorecard(self, context=None):
        rows = self.entries(context=context)
        segments = defaultdict(list)
        dimensions = {name: defaultdict(list) for name in ("issuer", "quality", "track")}
        for row in rows:
            segments[row["segment"]].append(row)
            for name, values in dimensions.items():
                if row[name]:
                    values[row[name]].append(row)
        from .monitoring import ProcessingMonitor

        return {
            "overall": summarize(rows),
            "segments": {name: summarize(items) for name, items in sorted(segments.items())},
            "dimensions": {
                name: {value: summarize(items) for value, items in sorted(values.items())}
                for name, values in dimensions.items()
            },
            "observations": len(rows),
            "processing": ProcessingMonitor(self.store).scorecard(context=context),
        }


def code(fields, key, optional=False):
    value = fields.get(key, "").strip()
    if not value and optional:
        return ""
    if not _CODE.fullmatch(value):
        raise IntakeError(f"Enter a short, de-identified {key} code using letters, numbers, dots, underscores or hyphens.")
    return value


def count(fields, key):
    value = fields.get(key, "").strip()
    if not re.fullmatch(r"[0-9]{1,8}", value):
        raise IntakeError(f"Enter a nonnegative whole number for {key.replace('_', ' ')}.")
    return int(value)


def seconds(fields, key):
    try:
        value = float(fields.get(key, ""))
    except (ValueError, TypeError) as exc:
        raise IntakeError(f"Enter positive {key.replace('_', ' ')}.") from exc
    if not isfinite(value) or not 0 < value <= 31_536_000:
        raise IntakeError(f"Enter positive {key.replace('_', ' ')} up to one year.")
    return value


def summarize(rows):
    by_metric = defaultdict(list)
    for row in rows:
        by_metric[row["metric"]].append(row)
    results = {}
    for metric, records in by_metric.items():
        kind = MEASURES[metric]["kind"]
        if kind == "rate":
            # Reason-coded rows may share an assessment denominator. Treat
            # those as detail and use the uncoded rows for the aggregate.
            aggregate = [row for row in records if not row["blocker"]]
            reasons = defaultdict(list)
            for row in records:
                if row["blocker"]:
                    reasons[row["blocker"]].append(row)
            result = rate(aggregate) if aggregate else {"numerator": None, "denominator": None, "percent": None}
            if reasons:
                result["reasons"] = {key: rate(items) for key, items in sorted(reasons.items())}
        elif kind == "paired":
            manual = median(row["manual_seconds"] for row in records)
            assisted = median(row["assisted_seconds"] for row in records)
            result = {"cases": len(records), "median_manual_seconds": manual,
                      "median_assisted_seconds": assisted, "reduction_percent": (manual - assisted) / manual * 100}
        else:
            eligible = sorted(row["assisted_seconds"] for row in records
                              if row["quality"].casefold() == "text"
                              and row["source_pages"] <= 30 and row["baseline_pages"] <= 150)
            sufficient = len(eligible) >= 2
            percentile = eligible[ceil(len(eligible) * 0.95) - 1] if sufficient else None
            result = {"cases": len(records), "eligible_cases": len(eligible),
                      "p50_seconds": (eligible[ceil(len(eligible) * 0.50) - 1] if sufficient else None),
                      "p95_seconds": percentile,
                      "meets_proposed_target": percentile <= 300 if percentile is not None else None}
        results[metric] = result
    return results


def rate(rows):
    numerator = sum(row["numerator"] for row in rows)
    denominator = sum(row["denominator"] for row in rows)
    return {"numerator": numerator, "denominator": denominator,
            "percent": numerator / denominator * 100 if denominator else None}
