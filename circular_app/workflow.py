"""Revisioned assessment records and review transitions for the local workspace."""
from contextlib import closing
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
import re
import json
from hashlib import sha256
from secrets import token_hex

from .sources import IntakeError
from .evidence import EVIDENCE_BLOCKER_CODES, annexure_references
from .authorization import require_context


def source_blockers(source):
    status = source["parse_status"]
    limited = status.casefold()
    if source["body_text"] and not (
        status.startswith("Partial extraction")
        or "needs manual inspection" in limited
        or re.search(r"\b[1-9][0-9]*\s+ocr\b", status, re.I)
        or re.search(r"\b[1-9][0-9]*\s+truncated\b", status, re.I)
    ):
        return []
    return [{"id": 1, "kind": "Source coverage", "value": "", "quote": "", "blocking": "yes",
             "blocker_code": (source["blocker_code"] if "blocker_code" in source.keys() else None) or "source_coverage",
             "reason": status + ". Review source coverage before approving."}]


def annexure_dependencies(text):
    dependencies = []
    for candidate in annexure_references(text):
        if candidate["heading_locator"]:
            continue
        reason = (
            "Reference has ambiguous extracted headings; verify the intended annexure against the original publication."
            if candidate["status"].startswith("Unconfirmed:") else
            "Reference not located in extracted text; verify against the original publication."
        )
        dependencies.append({
            "kind": "Annexure", "value": candidate["identifier"],
            "quote": candidate["quote"], "locator": candidate["locator"],
            "reason": reason,
            "information_owner": "Compliance", "blocking": "yes",
            "generated_candidate": True, "candidate_status": candidate["status"],
            "heading_locators": candidate.get("heading_locators", []),
        })
    return dependencies


class Workflow:
    def __init__(self, store):
        self.store = store
        with closing(store.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO workspace_identity VALUES (1, ?)", (token_hex(16),))
            self.workspace_key = store.workspace_key

    def _guard(self, context=None, entity=None, revision=None, roles=None):
        return require_context(context, self.store, entity=entity, revision=revision, roles=roles)


    def create(self, source_id, fields, actor, context=None):
        current = self._guard(context, entity=fields.get("entity"), roles={actor})
        source = self.store.get(source_id, context=current)
        if not source:
            raise IntakeError("Choose a saved circular.")
        required(fields, "entity", "product", "owner", "classification", "baseline")
        current = self._guard(current, entity=fields["entity"], roles={actor})
        payload = {
            "source_id": source_id, "source_version": source["version"], "source_digest": source["digest"],
            "parse_result_id": source["parse_result_id"], "parse_result_digest": source["parse_result_digest"],
            "source_text": source["body_text"], "entity": fields["entity"], "product": fields["product"],
            "owner": fields["owner"], "classification": fields["classification"],
            "profile": fields.get("profile", ""), "baseline": fields["baseline"],
            "profile_snapshot": fields.get("profile_snapshot"), "baseline_snapshot": fields.get("baseline_snapshot"),
            "obligations": [],
            "dependencies": [dict(row, id=index) for index, row in enumerate(
                source_blockers(source) + annexure_dependencies(source["body_text"]), 1)],
            "dates": [], "gaps": [], "stories": [],
            "state": "Draft", "compliance": None, "product_approval": None,
            "exports": [], "jira": {}, "reviewer": "", "return_reason": "",
            "validation_state": "not_run", "blocker_code": source["blocker_code"],
            "proposal_provenance": [], "evidence_blockers": [],
        }
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            # Assessment IDs remain stable aggregate IDs across the shared
            # database; workspace_key is the authorization boundary.
            identifier = db.execute("SELECT COALESCE(MAX(assessment),0)+1 FROM assessment_revision").fetchone()[0]
            self.insert(db, identifier, 1, payload, actor, "Created", self.workspace_key)
        return identifier

    @staticmethod
    def insert(db, identifier, revision, data, actor, event, workspace_key=None, idempotency_key=None):
        runs = data.get("generation_runs") or []
        latest = runs[-1] if runs and isinstance(runs[-1], dict) else {}
        anchors = []
        for row in (data.get("obligations") or []) + (data.get("post_approval_proposals") or []):
            if isinstance(row, dict) and row.get("anchor_hash"):
                anchors.append(row["anchor_hash"])
        anchor_digest = sha256(json.dumps(sorted(anchors), separators=(",", ":")).encode()).hexdigest() if anchors else None
        values = (
            data.get("validation_state"), data.get("blocker_code"), latest.get("parser_version"),
            latest.get("model_version"), latest.get("template_version") or (latest.get("templates") or [None])[0], latest.get("configuration_version"),
            data.get("job_id"), data.get("run_id"), data.get("parse_result_id"), anchor_digest,
        )
        columns = "assessment,revision,payload,actor,event,workspace_key,idempotency_key,validation_state,blocker_code,parser_version,model_version,template_version,configuration_version,job_id,run_id,parse_result_id,anchor_digest"
        row_values = (identifier, revision, json.dumps(data, ensure_ascii=False), actor, event, workspace_key, idempotency_key, *values)
        placeholders = ",".join("?" for _ in row_values)
        if idempotency_key:
            db.execute(f"INSERT INTO assessment_revision ({columns}) VALUES ({placeholders})", row_values)
            return
        db.execute(f"INSERT INTO assessment_revision ({columns}) VALUES ({placeholders})", row_values)

    def records(self, context=None):
        current = self._guard(context)
        with closing(self.store.connect()) as db:
            rows = db.execute("""
                SELECT latest.* FROM assessment_revision AS latest
                WHERE latest.workspace_key = ?
                  AND revision = (SELECT MAX(revision) FROM assessment_revision WHERE workspace_key = latest.workspace_key AND assessment = latest.assessment)
                ORDER BY assessment DESC
            """, (self.workspace_key,)).fetchall()
        result = [decode(row) for row in rows]
        return [row for row in result if current.permits(row["data"].get("entity"))]

    def activity_metrics(self, context=None):
        self._guard(context)
        with closing(self.store.connect()) as db:
            completed = db.execute("""
                SELECT COUNT(DISTINCT r.assessment)
                FROM assessment_revision AS r
                WHERE r.workspace_key = ? AND r.event='compliance' AND json_extract(r.payload, '$.compliance') IS NOT NULL
            """, (self.workspace_key,)).fetchone()[0]
            activation = db.execute("""
                SELECT r.created, s.final_url
                FROM assessment_revision r
                JOIN source s ON s.id=json_extract(r.payload, '$.source_id')
                WHERE r.workspace_key = ? AND r.event='export_csv'
                ORDER BY r.created, r.assessment, r.revision LIMIT 1
            """, (self.workspace_key,)).fetchone()
            repeat_completed = bool(activation and db.execute("""
                SELECT 1 FROM assessment_revision r
                JOIN source s ON s.id=json_extract(r.payload, '$.source_id')
                WHERE r.workspace_key = ? AND r.event='compliance' AND json_extract(r.payload, '$.compliance') IS NOT NULL
                  AND r.created > ? AND s.final_url != ? LIMIT 1
            """, (self.workspace_key, activation["created"], activation["final_url"])).fetchone())
            latencies = [round(row[0], 2) for row in db.execute("""
                SELECT (julianday(MIN(r.created)) - julianday(c.created)) * 86400
                FROM assessment_revision r
                JOIN assessment_revision c ON c.workspace_key=r.workspace_key AND c.assessment=r.assessment AND c.revision=1
                WHERE r.workspace_key = ? AND r.event IN ('generate', 'generate_model')
                  AND json_array_length(json_extract(r.payload, '$.obligations')) > 0
                GROUP BY r.assessment
            """, (self.workspace_key,))]
        return {"completed_assessments": completed, "workspace_activated": bool(activation),
                "repeat_completed_on_distinct_source": repeat_completed,
                "elapsed_to_first_draft_seconds": latencies}

    def scorecard(self, context=None):
        self._guard(context)
        with closing(self.store.connect()) as db, db:
            total = db.execute("SELECT COUNT(DISTINCT assessment) FROM assessment_revision WHERE workspace_key = ?", (self.workspace_key,)).fetchone()[0]
            for_review = db.execute(
                "SELECT COUNT(DISTINCT assessment) FROM assessment_revision WHERE workspace_key = ? AND event='submit'", (self.workspace_key,)
            ).fetchone()[0]
            report_counts = db.execute("""
                SELECT COUNT(CASE WHEN event='export_report' THEN 1 END),
                       COUNT(CASE WHEN event='export_csv' THEN 1 END)
                FROM assessment_revision WHERE workspace_key = ?
            """, (self.workspace_key,)).fetchone()
            reports, csvs = report_counts[0], report_counts[1]
        return {"Assessments": total, "Submitted for Compliance": for_review,
                "Reports exported": reports, "CSV batches exported": csvs}

    def history(self, identifier, visible_days=None, context=None, revision=None):
        current = self._guard(context, revision=revision)
        pinned_revision = revision if revision is not None else current.revision
        visible_interval = f"-{visible_days} days" if visible_days is not None else None
        with closing(self.store.connect()) as db:
            rows = db.execute("""
                SELECT * FROM assessment_revision
                WHERE workspace_key = ? AND assessment=? AND (CAST(? AS INTEGER) IS NULL OR revision = ?)
                  AND (CAST(? AS INTEGER) IS NULL OR created >= datetime('now', ?))
                ORDER BY revision DESC
            """, (self.workspace_key, identifier, pinned_revision, pinned_revision, visible_days, visible_interval)).fetchall()
        result = [decode(row) for row in rows]
        visible = []
        for row in result:
            row_context = self._guard(current, revision=row["revision"])
            if row_context.permits(row["data"].get("entity")):
                visible.append(row)
        return visible

    def mutate(self, identifier, expected, actor, action, fields, identity=None, context=None, idempotency_key=None):
        if action == "generate_model":
            from .model_provider import generate_proposals
            if actor != "analyst":
                raise IntakeError("Only an Analyst can request model proposals.")
            records = self.history(identifier, context=context)
            if not records:
                raise IntakeError("This assessment changed. Reload the current revision.")
            if records[0]["revision"] != expected:
                raise IntakeError("This assessment changed. Reload the current revision.")
            text = records[0]["data"]["source_text"]
            if not text:
                raise IntakeError("Extract source text before proposing obligations.")
            try:
                fields = {**fields, "candidates": generate_proposals(text)}
            except Exception as exc:
                from .model_provider import ModelError
                if not isinstance(exc, ModelError):
                    raise
                fields = {**fields, "candidates": [], "evidence_blocker": {
                    "code": exc.code, "state": "blocked", "next_action": "manual_review",
                }}
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM assessment_revision WHERE workspace_key=? AND assessment=? ORDER BY revision DESC LIMIT 1",
                (self.workspace_key, identifier),
            ).fetchone()
            if not row:
                raise IntakeError("This assessment changed. Reload the current revision.")
            data = json.loads(row["payload"])
            self._guard(context, entity=data.get("entity"), revision=expected, roles={actor})
            if idempotency_key:
                existing = db.execute(
                    "SELECT * FROM assessment_revision WHERE workspace_key=? AND idempotency_key=?",
                    (self.workspace_key, idempotency_key),
                ).fetchone()
                if existing:
                    if existing["event"] != action or existing["actor"] != (identity or actor):
                        raise IntakeError("This idempotency key is bound to a different request.")
                    return decode(existing)["data"]
            if row["revision"] != expected:
                raise IntakeError("This assessment changed. Reload the current revision.")
            if action == "revise":
                fields = dict(fields)
                for kind in ("profile", "baseline"):
                    snapshot = fields.get(kind + "_snapshot")
                    if snapshot and not isinstance(snapshot, dict):
                        raise IntakeError("Choose a valid saved catalog version.")
            if action == "repin":
                if not re.fullmatch(r"[0-9]{1,18}", fields.get("source_id", "")):
                    raise IntakeError("Enter a saved source ID.")
                source = db.execute("SELECT * FROM source WHERE workspace_key=? AND id=?", (self.workspace_key, int(fields["source_id"]))).fetchone()
                if not source or not source["body_text"]:
                    raise IntakeError("Select a saved source with extracted text.")
                fields = {**fields, "source": dict(source)}
            if action == "dependency" and fields.get("linked_source"):
                identifier_text = fields["linked_source"]
                if not re.fullmatch(r"[0-9]{1,18}", identifier_text):
                    raise IntakeError("Enter a saved supporting source ID.")
                supporting = db.execute("SELECT id, version, digest FROM source WHERE workspace_key=? AND id=?",
                                        (self.workspace_key, int(identifier_text))).fetchone()
                if not supporting:
                    raise IntakeError("The supporting source was not found.")
                fields = {**fields, "supporting_snapshot": dict(supporting)}
            apply(data, actor, action, fields, identity=identity)
            if action in {"compliance", "product"}:
                decision = data["compliance"] if action == "compliance" else data["product_approval"]
                if decision:
                    decision.update(revision=expected + 1, timestamp=utc_stamp(),
                                    entity=data["entity"], product=data["product"])
            if action in {"export_report", "export_csv"}:
                exported = data["exports"][-1]
                exported.update(revision=expected, timestamp=utc_stamp(),
                                entity=data["entity"], product=data["product"],
                                source_id=data["source_id"], source_version=data["source_version"],
                                approval_revision=(data["product_approval"] or data["compliance"]).get("revision"))
                if action == "export_csv":
                    from .delivery import csv_mapping_from_env, workspace_origin
                    exported["mapping"] = csv_mapping_from_env()
                    exported["origin"] = workspace_origin()
                    exported["stories"] = [story["id"] for story in active_stories(data)]
            self.insert(db, identifier, expected + 1, data, identity or actor, action, self.workspace_key, idempotency_key)
        return data


    def jira_batch(self, identifier, expected, actor, client, identity=None, origin="", context=None,
                   snapshot_id=None, idempotency_key=None, request_id=None):
        if actor != "product":
            raise IntakeError("Only Product can create a Jira batch.")
        if snapshot_id is None:
            raise IntakeError("A current usable Jira mapping preview is required before dispatch.")
        history = self.history(identifier, context=context)
        if not history or history[0]["revision"] != expected:
            raise IntakeError("This assessment changed. Reload the current revision.")
        data = history[0]["data"]
        approved = data["product_approval"]
        if not approved or not data["compliance"]:
            raise IntakeError("Current Product and Compliance approvals are required.")
        from .delivery import JiraDispatchService

        return JiraDispatchService(self.store).dispatch_batch(
            identifier, expected, snapshot_id, active_stories(data), context=context, client=client,
            idempotency_key=idempotency_key, request_id=request_id, origin=origin,
        )

    def jira_mapping_preview(self, identifier, expected, *, origin="", context=None, request_id=None):
        """Create a complete, immutable Jira mapping preview for the approved batch."""
        from .delivery import JiraMappingService

        return JiraMappingService(self.store).preview(
            identifier, expected, context=context, origin=origin, request_id=request_id,
        )

    def jira_mapping_snapshot(self, snapshot_id, *, context=None):
        from .delivery import JiraMappingService

        return JiraMappingService(self.store).snapshot(snapshot_id, context=context)

    def jira_reconcile(self, intent_id, *, context=None, client=None, request_id=None,
                       decision=None, rationale=None, assessment=None):
        """Reconcile one durable Jira intent without permitting a provider write."""
        from .delivery import JiraDispatchService

        return JiraDispatchService(self.store).reconcile_intent(
            intent_id, context=context, client=client, request_id=request_id,
            decision=decision, rationale=rationale, assessment=assessment,
        )

    def jira(self, identifier, expected, actor, action, target, client, identity=None, origin="", context=None,
             snapshot_id=None, idempotency_key=None, request_id=None):
        if action == "jira_reconcile":
            if actor != "product":
                raise IntakeError("Only Product can reconcile a Jira handoff.")
            return self.jira_reconcile(
                str(target), context=context, client=client, request_id=request_id,
            )
        from .delivery import correlation_marker

        if actor != "product":
            raise IntakeError("Only Product can start or reconcile a Jira handoff.")
        if action == "jira_create" and snapshot_id is None:
            raise IntakeError("A current usable Jira mapping preview is required before dispatch.")
        if action == "jira_create" and snapshot_id is not None:
            from .delivery import JiraDispatchService

            return JiraDispatchService(self.store).dispatch_story(
                identifier, expected, str(target), snapshot_id, context=context, client=client,
                idempotency_key=idempotency_key, request_id=request_id, origin=origin,
            )
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM assessment_revision WHERE workspace_key=? AND assessment=? ORDER BY revision DESC LIMIT 1",
                (self.workspace_key, identifier),
            ).fetchone()
            if not row or row["revision"] != expected:
                raise IntakeError("This assessment changed. Reload the current revision.")
            data = json.loads(row["payload"])
            self._guard(context, entity=data.get("entity"), revision=expected, roles={actor})
            story = item(data["stories"] if action == "jira_reconcile" else active_stories(data), target)
            key = str(story["id"])
            destination = [client.config.base_url, client.config.project]
            attempts = data["jira"]
            prior = attempts.get(key)
            if prior and prior["destination"] != destination:
                raise IntakeError("Reconcile the prior Jira destination before changing it.")
            story_identity = f"{identifier}-{key}"
            marker = prior["marker"] if prior else correlation_marker(self.workspace_key, "/".join(destination), story_identity)
            payload = {**story, "id": story_identity}
            if origin:
                approval_revision = data.get("product_approval", {}).get("revision") if data["product_approval"] else None
                payload["source_url"] = origin + story["source_url"]
                payload["gap_id"] = "\n".join(
                    f"{origin}/assessments/{identifier}?revision={approval_revision or expected}#gap-{gap_id}"
                    for gap_id in linked_gap_ids(story)
                )
            if action == "jira_reconcile":
                if not prior or prior["status"] not in {"uncertain", "dispatching"}:
                    raise IntakeError("There is no uncertain Jira attempt to reconcile.")
            else:
                if not data["product_approval"] or not data["compliance"]:
                    raise IntakeError("Current Product and Compliance approvals are required.")
                preview = client.preview(payload, marker)
                if action == "jira_preview":
                    return preview
                if prior and prior["status"] != "failed":
                    raise IntakeError("This story was dispatched. Inspect or reconcile the saved attempt.")
                attempts[key] = {
                    "destination": destination, "marker": marker, "status": "dispatching",
                    "approved_revision": (data["product_approval"] or {}).get("revision"),
                    "source_url": payload["source_url"], "gap_url": payload["gap_id"],
                    "started_at": utc_stamp(),
                }
                self.insert(db, identifier, expected + 1, data, identity or actor, "Jira dispatch authorized", self.workspace_key)
        result = client.lookup(marker) if action == "jira_reconcile" else client.create(payload, marker)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute(
                "SELECT * FROM assessment_revision WHERE workspace_key=? AND assessment=? ORDER BY revision DESC LIMIT 1",
                (self.workspace_key, identifier),
            ).fetchone()
            current = json.loads(latest["payload"])
            if current["jira"][key]["status"] == "created":
                return current["jira"][key]
            current["jira"][key] = {
                **current["jira"][key], **asdict(result), "status": "uncertain" if result.status == "not_found" else result.status,
                "destination": destination, "marker": marker,
            }
            self.insert(db, identifier, latest["revision"] + 1, current, identity or actor, "Jira outcome recorded", self.workspace_key)
        return current["jira"][key]

    def dispatch(self, identifier, expected, story_id, snapshot_id, client, *, context=None,
                 idempotency_key=None, request_id=None, origin=""):
        """Owner command for one snapshot-bound Jira story dispatch."""
        return self.jira(identifier, expected, "product", "jira_create", str(story_id), client,
                         context=context, snapshot_id=snapshot_id, idempotency_key=idempotency_key,
                         request_id=request_id, origin=origin)

    def dispatch_batch(self, identifier, expected, snapshot_id, client, *, context=None,
                       idempotency_key=None, request_id=None, origin=""):
        """Owner command for a snapshot-bound batch with independent outcomes."""
        return self.jira_batch(identifier, expected, "product", client, context=context,
                               snapshot_id=snapshot_id, idempotency_key=idempotency_key,
                               request_id=request_id, origin=origin)


def decode(row):
    record = dict(row)
    record["data"] = json.loads(record.pop("payload"))
    return record




def utc_stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def normalized_date(value):
    clean = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", value, flags=re.I).replace(",", "")
    for layout in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(clean, layout).date().isoformat()
        except ValueError:
            continue
    return None


def required(fields, *keys):
    for key in keys:
        if not fields.get(key, "").strip():
            raise IntakeError(f"Enter {key.replace('_', ' ')}.")


def item(items, value):
    target = next((row for row in items if str(row["id"]) == value), None)
    if target is None:
        raise IntakeError("Choose a record from this assessment.")
    return target


def append(items, fields):
    row = {**fields, "id": len(items) + 1}
    items.append(row)
    return row



def active_stories(data):
    return [row for row in data["stories"] if not row.get("superseded")]


def linked_gap_ids(story):
    """Return every distinct gap ID linked to a story, including grouped stories."""
    return list(dict.fromkeys(str(gap_id) for gap_id in
                              (story.get("linked_gaps") or [story["gap_id"]])))

def blockers(data):
    issues = []
    if data.get("validation_state") == "blocked" or data.get("blocker_code"):
        issues.append("Evidence validation is blocked and requires manual review.")
    if any(isinstance(row, dict) and row.get("validation_state") == "blocked"
           for row in (data.get("obligations") or []) + (data.get("post_approval_proposals") or [])):
        issues.append("A proposal has unresolved evidence validation.")
    active = [row for row in data["obligations"] if row["state"] != "Rejected"]
    if not active:
        issues.append("No reviewed obligations.")
    if any(row["state"] != "Confirmed" or row.get("applicability", "Needs review") == "Needs review"
           for row in active):
        issues.append("An obligation or its applicability still needs Compliance review.")
    if any(row["blocking"] == "yes" for row in data["dependencies"] + data["dates"]):
        issues.append("Unresolved material source dependency or date.")
    active_ids = {row["id"] for row in active}
    if any(row["obligation"] not in active_ids for row in data["gaps"]):
        issues.append("A gap links to a superseded obligation. Remap it before approval.")
    if any(row.get("blocking") == "yes" for row in data["gaps"]):
        issues.append("A material gap needs evidence.")
    return issues


def apply(data, actor, action, fields, identity=None):
    identity = identity or actor
    from .evidence import anchor_supported, applicability, extract_dates, extract_references, propose, resolve_anchor

    allowed = {
        "generate": {"analyst"}, "generate_model": {"analyst"}, "revise": {"analyst"}, "repin": {"analyst"}, "obligation": {"analyst"}, "split": {"analyst"}, "merge": {"analyst"}, "disposition": {"compliance"},
        "triage": {"analyst"}, "dependency": {"analyst", "compliance"}, "date": {"analyst", "compliance"},
        "gap": {"analyst", "product"}, "evidence": {"analyst", "product"},
        "verify": {"compliance"}, "submit": {"analyst"}, "compliance": {"compliance"},
        "story": {"analyst", "product"}, "group": {"analyst", "product"}, "split_story": {"analyst", "product"}, "draft_from_gap": {"analyst", "product"}, "product_submit": {"analyst", "product"},
        "product": {"product"}, "export_report": {"analyst", "compliance", "product"},
        "export_csv": {"analyst", "product"},
    }
    if actor not in allowed.get(action, set()):
        raise IntakeError("This action requires a different workspace role.")
    material = {"revise", "repin", "obligation", "split", "merge", "triage", "disposition",
                "dependency", "date", "gap", "evidence", "verify"}
    delivery_change = material | {"story", "group", "split_story", "draft_from_gap"}
    if action in material:
        data.update(state="Draft", compliance=None, product_approval=None)
    if action in delivery_change:
        for exported in data["exports"]:
            if exported["type"] == "export_csv":
                exported["requires_review"] = True
        for attempt in data["jira"].values():
            attempt["requires_review"] = True
    if action == "revise":
        required(fields, "profile", "baseline")
        data["profile"], data["baseline"] = fields["profile"], fields["baseline"]
        data["profile_snapshot"] = fields.get("profile_snapshot")
        data["baseline_snapshot"] = fields.get("baseline_snapshot")
        for obligation in data["obligations"]:
            obligation["applicability"] = "Needs review"
        for gap in data["gaps"]:
            gap["classification"] = "Insufficient evidence"
            gap["blocking"] = "yes"
    elif action == "repin":
        required(fields, "reason")
        source = fields["source"]
        data.update(source_id=source["id"], source_version=source["version"],
                    source_digest=source["digest"], source_text=source["body_text"],
                    parse_result_id=source["parse_result_id"], parse_result_digest=source["parse_result_digest"],
                    validation_state="not_run", blocker_code=source["blocker_code"])
        data["evidence_blockers"] = []
        data.pop("candidate_dates", None)
        data.pop("candidate_references", None)
        for row in data["obligations"]:
            anchor = resolve_anchor(data["source_text"], row["quote"], data.get("parse_result_id"))
            row.update(state="Needs review", applicability="Needs review",
                       anchor_valid=anchor["valid"], anchor_id=anchor["anchor_id"],
                       anchor_hash=anchor["anchor_hash"], anchor_offset=anchor["offset"],
                       parse_result_id=data.get("parse_result_id"),
                       blocker_code=None if anchor["valid"] else anchor["code"])
        for row in data["dependencies"] + data["dates"]:
            if row["kind"] != "Internal":
                row["blocking"] = "yes"
        data["dependencies"] = [row for row in data["dependencies"]
                                if not row.get("generated_candidate")]
        for issue in source_blockers(source):
            append(data["dependencies"], issue)
        for issue in annexure_dependencies(source["body_text"]):
            append(data["dependencies"], issue)
        for gap in data["gaps"]:
            gap.update(blocking="yes", verification="Unverified")
        for story in data["stories"]:
            story["source_url"] = f"/sources/{source['id']}"
            story["needs_review"] = True
        data["source_change_reason"] = fields["reason"]
    elif action in {"generate", "generate_model"}:
        if not data["source_text"]:
            raise IntakeError("Extract source text before proposing obligations.")
        for key in ("job_id", "run_id", "parser_version", "model_version", "template_version", "configuration_version", "parse_result_id"):
            if fields.get(key) is not None:
                if key == "parse_result_id" and fields[key] != data.get("parse_result_id"):
                    raise IntakeError("The proposal parse-result pin is stale.", "stale_evidence")
                data[key] = fields[key]
        if fields.get("evidence_blocker"):
            blocker = fields["evidence_blocker"]
            supplied_code = blocker.get("code") if isinstance(blocker, dict) else None
            code = supplied_code if supplied_code in EVIDENCE_BLOCKER_CODES else "evidence_malformed"
            data.setdefault("evidence_blockers", []).append({
                "code": code,
                "state": "blocked", "next_action": "manual_review",
                "source_id": data["source_id"], "source_version": data["source_version"],
                "source_digest": data["source_digest"], "parse_result_id": data.get("parse_result_id"),
                "timestamp": utc_stamp(),
            })
            data.update(validation_state="blocked", blocker_code=code, state="Draft")
            data.setdefault("proposal_provenance", []).append({
                "source_id": data["source_id"], "source_version": data["source_version"],
                "source_digest": data["source_digest"], "parse_result_id": data.get("parse_result_id"),
                "parser_version": fields.get("parser_version", "parser-v1"),
                "model_version": fields.get("model_version", "extractive"),
                "template_version": fields.get("template_version", "extractive-v1"),
                "configuration_version": fields.get("configuration_version", "processing-v1"),
                "job_id": data.get("job_id"), "run_id": data.get("run_id"),
                "validation_state": "blocked", "blocker_code": code,
            })
            data.setdefault("generation_runs", []).append({
                "source_id": data["source_id"], "source_version": data["source_version"],
                "source_digest": data["source_digest"], "parse_result_id": data.get("parse_result_id"),
                "parser_version": fields.get("parser_version", "parser-v1"),
                "model_version": fields.get("model_version", "extractive"),
                "template_version": fields.get("template_version", "extractive-v1"),
                "configuration_version": fields.get("configuration_version", "processing-v1"),
                "validation_state": "blocked", "blocker_code": code,
                "count": 0, "timestamp": utc_stamp(),
            })
            return
        bucket = data.setdefault("post_approval_proposals", []) if data["compliance"] else data["obligations"]
        seen = {(row["quote"], row["action"]) for row in bucket}
        candidates = fields["candidates"] if action == "generate_model" else propose(data["source_text"])
        validation = "valid"
        blocker_code = None
        safe_candidates = []
        for candidate in candidates:
            if not isinstance(candidate, dict):
                validation, blocker_code = "blocked", "evidence_malformed"
                continue
            key = candidate.get("quote", ""), candidate.get("action", "")
            if key not in seen:
                quote, claim = key
                if (not isinstance(quote, str) or not isinstance(claim, str)
                        or len(quote) > 1500 or len(claim) > 1500 or not quote.strip() or not claim.strip()):
                    validation, blocker_code = "blocked", "evidence_malformed"
                    continue
                anchor = resolve_anchor(data["source_text"], quote, data.get("parse_result_id"))
                anchor_valid = anchor["valid"] and candidate.get("anchor_valid", True) is not False
                if not anchor_valid:
                    validation, blocker_code = "blocked", anchor["code"] or candidate.get("anchor_code") or "anchor_unresolved"
                snapshot = data.get("profile_snapshot") or {}
                facts = {**snapshot, "entity": data["entity"], "product": data["product"],
                         "classification": data["classification"], "role": snapshot.get("role") or data["profile"]}
                result = applicability(facts, candidate)
                safe = {key: candidate.get(key, "") for key in ("quote", "actor", "action", "condition", "exception", "date")}
                safe.update({"state": "Needs review", "origin": candidate.get("provider", "Extractive draft"),
                             "proposed_applicability": result["state"],
                             "applicability_rationale": result["rationale"], "profile_facts": result["facts"],
                             "validation_state": "valid" if anchor_valid else "blocked",
                             "blocker_code": None if anchor_valid else (anchor["code"] or candidate.get("anchor_code") or "anchor_unresolved"),
                             "anchor_valid": anchor_valid, "anchor_id": anchor["anchor_id"] if anchor_valid else None,
                             "anchor_hash": anchor["anchor_hash"], "anchor_offset": anchor["offset"] if anchor_valid else None,
                             "parse_result_id": data.get("parse_result_id"),
                             "provider": candidate.get("provider", "Extractive"),
                             "model": candidate.get("model", ""),
                             "template_version": candidate.get("template_version", "extractive-v1")})
                append(bucket, safe)
                safe_candidates.append(safe)
                seen.add(key)
        if validation == "blocked":
            data.setdefault("evidence_blockers", []).append({
                "code": blocker_code or "evidence_malformed", "state": "blocked",
                "next_action": "manual_review", "source_id": data["source_id"],
                "source_version": data["source_version"], "source_digest": data["source_digest"],
                "parse_result_id": data.get("parse_result_id"), "timestamp": utc_stamp(),
            })
        data["validation_state"] = validation
        data["blocker_code"] = blocker_code
        configuration_version = fields.get("configuration_version", "processing-v1")
        data.setdefault("proposal_provenance", []).append({
            "source_id": data["source_id"], "source_version": data["source_version"],
            "source_digest": data["source_digest"], "parse_result_id": data.get("parse_result_id"),
            "parser_version": fields.get("parser_version", "parser-v1"),
            "model_version": fields.get("model_version", "extractive"),
            "template_version": fields.get("template_version", "extractive-v1"),
            "configuration_version": configuration_version,
            "job_id": data.get("job_id"), "run_id": data.get("run_id"),
            "validation_state": validation, "blocker_code": blocker_code,
        })
        data.setdefault("generation_runs", []).append({
            "source_id": data["source_id"], "source_version": data["source_version"],
            "source_digest": data["source_digest"], "parse_result_id": data.get("parse_result_id"),
            "parser_version": fields.get("parser_version", "parser-v1"),
            "model_version": fields.get("model_version", "extractive"),
            "configuration_version": configuration_version,
            "template_version": fields.get("template_version", "extractive-v1"),
            "baseline": (data.get("baseline_snapshot") or {}).get("version"),
            "providers": list(dict.fromkeys(row.get("provider", "Extractive") for row in safe_candidates)),
            "models": list(dict.fromkeys(row.get("model", "") for row in safe_candidates)),
            "template_version": fields.get("template_version", "extractive-v1"),
            "templates": list(dict.fromkeys(row.get("template_version", "extractive-v1") for row in safe_candidates)),
            "validation_state": validation, "blocker_code": blocker_code,
            "anchor_digest": sha256(json.dumps(sorted(row.get("anchor_hash") for row in safe_candidates if row.get("anchor_hash")), separators=(",", ":")).encode()).hexdigest() if safe_candidates else None,
            "count": len(safe_candidates), "timestamp": utc_stamp(),
        })
        data["candidate_dates"] = extract_dates(data["source_text"])
        data["candidate_references"] = extract_references(data["source_text"])
    elif action == "obligation":
        required(fields, "quote", "action")
        anchor = resolve_anchor(data["source_text"], fields["quote"], data.get("parse_result_id"))
        if not anchor["valid"]:
            raise IntakeError("The quotation does not match the pinned source text.", anchor["code"])
        row = {
            **{key: fields.get(key, "") for key in ("quote", "actor", "action", "locator", "condition", "exception")},
            "state": "Needs review", "origin": "Analyst draft", "applicability": "Needs review",
            "anchor_valid": True, "anchor_id": anchor["anchor_id"], "anchor_hash": anchor["anchor_hash"],
            "anchor_offset": anchor["offset"], "parse_result_id": data.get("parse_result_id"),
        }
        if fields.get("target"):
            item(data["obligations"], fields["target"]).update(row, anchor_valid=True, evidence_issue="")
        else:
            append(data["obligations"], row)
    elif action in {"split", "merge"}:
        required(fields, "target", "quote", "claim")
        originals = [item(data["obligations"], fields["target"])]
        if action == "merge":
            required(fields, "second")
            if fields["target"] == fields["second"]:
                raise IntakeError("Choose two different obligations.")
            originals.append(item(data["obligations"], fields["second"]))
        else:
            required(fields, "second_quote", "second_claim")
            if fields["quote"] == fields["second_quote"] and fields["claim"] == fields["second_claim"]:
                raise IntakeError("Enter two distinct claims.")
        claims = [(fields["quote"], fields["claim"])]
        if action == "split":
            claims.append((fields["second_quote"], fields["second_claim"]))
        resolved_claims = []
        for quote, claim in claims:
            anchor = resolve_anchor(data["source_text"], quote, data.get("parse_result_id"))
            if not anchor["valid"]:
                raise IntakeError("Every new quotation must match the pinned source.", anchor["code"])
            resolved_claims.append((quote, claim, anchor))
        for row in originals:
            if row["state"] == "Rejected":
                raise IntakeError("Choose active obligations.")
            row["state"] = "Rejected"
            row["reason"] = f"Superseded by analyst {action}"
        for quote, claim, anchor in resolved_claims:
            append(data["obligations"], {"quote": quote, "action": claim, "origin": f"Analyst {action}",
                                          "state": "Needs review", "applicability": "Needs review",
                                          "anchor_valid": True, "anchor_id": anchor["anchor_id"],
                                          "anchor_hash": anchor["anchor_hash"], "anchor_offset": anchor["offset"],
                                          "parse_result_id": data.get("parse_result_id")})
    elif action == "triage":
        required(fields, "target", "reason")
        target = item(data["obligations"], fields["target"])
        if fields.get("decision") not in {"Ready for review", "Needs information", "Exclude proposal"}:
            raise IntakeError("Choose a triage disposition.")
        if fields["decision"] == "Needs information":
            required(fields, "information_owner")
        target.update(triage=fields["decision"], triage_reason=fields["reason"],
                      information_owner=fields.get("information_owner", ""))
    elif action == "disposition":
        required(fields, "reason")
        target = item(data["obligations"], fields.get("target"))
        state = fields.get("decision")
        applicability = fields.get("applicability")
        if state not in {"Confirmed", "Rejected", "Needs review"} or applicability not in {
            "Applicable", "Conditionally applicable", "Not applicable", "Needs review"
        }:
            raise IntakeError("Choose a valid review disposition.")
        anchor = resolve_anchor(data["source_text"], target.get("quote", ""), data.get("parse_result_id"))
        if state == "Confirmed" and (target.get("anchor_valid") is False or not anchor["valid"]
                                     or (target.get("parse_result_id") and target.get("parse_result_id") != data.get("parse_result_id"))
                                     or (target.get("anchor_id") and target.get("anchor_id") != anchor["anchor_id"])):
            raise IntakeError("Resolve the quotation against the pinned source first.", anchor["code"] or "stale_evidence")
        target.update(state=state, applicability=applicability, reason=fields["reason"], reviewer=identity)
    elif action in {"dependency", "date"}:
        required(fields, "kind", "reason")
        kinds = ({"Amends", "Supersedes", "Clarifies", "Extends", "Annexure", "Source coverage"}
                 if action == "dependency" else {"Publication", "Effective", "Implementation", "Reporting", "Internal"})
        if fields["kind"] not in kinds or fields.get("blocking") not in {"yes", "no"}:
            raise IntakeError("Choose a supported type and blocker disposition.")
        value = fields.get("value", "")
        trigger = fields.get("trigger_date", "")
        if action == "date" and trigger:
            if fields["kind"] == "Internal" or actor != "compliance":
                raise IntakeError("Compliance must verify a relative sourced date.")
            quote = fields.get("quote", "")
            rules = [candidate["rule"] for candidate in extract_dates(quote) if candidate["rule"]]
            if not anchor_supported(data["source_text"], quote) or len(rules) != 1:
                raise IntakeError("Cite a single matching relative-date rule.")
            days = re.search(r"(?i)within (\d{1,4}) (?:calendar )?days?\b", rules[0])
            if not days:
                raise IntakeError("Only calendar-day calculations are supported. Keep other dates unresolved.")
            try:
                calculated = (date.fromisoformat(trigger) + timedelta(days=int(days[1]))).isoformat()
            except (ValueError, OverflowError) as exc:
                raise IntakeError("Enter an ISO trigger date within range.") from exc
            if value and calculated != value:
                raise IntakeError("The entered date does not match the cited rule and trigger.")
            value = calculated
        if action == "date" and value:
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise IntakeError("Enter an ISO date such as 2027-04-01.") from exc
            if fields["kind"] != "Internal":
                quote = fields.get("quote", "")
                if not anchor_supported(data["source_text"], quote) or (not trigger and not any(
                    candidate["value"] and normalized_date(candidate["value"]) == value
                    for candidate in extract_dates(quote)
                )):
                    raise IntakeError("A sourced date must appear in the matching quotation.")
                if actor != "compliance":
                    raise IntakeError("Compliance must record or confirm sourced dates.")
        bucket = data["dependencies" if action == "dependency" else "dates"]
        if action == "dependency" and fields.get("target"):
            existing = item(bucket, fields["target"])
            if existing.get("generated_candidate"):
                if actor != "compliance" or identity != data.get("reviewer"):
                    raise IntakeError("Only the assigned Compliance reviewer can disposition this annexure candidate.")
                if fields["kind"] != "Annexure" or fields["blocking"] != "no":
                    raise IntakeError("Record a reasoned Compliance disposition to resolve this annexure candidate.")
                existing.update(
                    blocking="no", disposition="Reviewed against original", reviewer=identity,
                    disposition_reason=fields["reason"], disposition_actor=identity,
                )
                return
            if existing["kind"] == "Source coverage" and (
                fields["kind"] != "Source coverage" or (fields["blocking"] == "no" and actor != "compliance")
            ):
                raise IntakeError("Compliance must disposition source coverage with a reason.")

        row = {key: fields.get(key, "") for key in ("kind", "reason", "quote", "blocking", "information_owner")}
        row.update(value=value, trigger_date=trigger, actor=identity)
        if action == "dependency":
            row["supporting_source"] = fields.get("supporting_snapshot")
        if fields.get("target"):
            item(bucket, fields["target"]).update(row)
        else:
            append(bucket, row)
    elif action == "gap":
        required(fields, "feature", "owner", "reason", "next_action")
        obligation = item(data["obligations"], fields.get("obligation"))
        classification = fields.get("classification")
        if classification not in {"Covered in baseline", "Partially covered", "Missing from baseline",
                                  "Conflicts with baseline", "Insufficient evidence", "Not applicable"}:
            raise IntakeError("Choose a supported classification.")
        if classification == "Not applicable" and (obligation.get("applicability") != "Not applicable"
                                                    or obligation["state"] != "Confirmed"):
            raise IntakeError("Compliance must confirm exclusion first.")
        if classification in {"Covered in baseline", "Partially covered", "Conflicts with baseline"} and not (
            fields.get("excerpt") and fields["excerpt"] in data["baseline"]
        ):
            raise IntakeError("Add an exact excerpt from the pinned baseline.")
        row = {key: fields.get(key, "") for key in
               ("feature", "owner", "reason", "next_action", "destination", "excerpt", "classification", "blocking")}
        row["citation"] = obligation["quote"]
        row.update(obligation=obligation["id"], evidence="", verification="Unverified")
        if fields.get("target"):
            item(data["gaps"], fields["target"]).update(row)
        else:
            append(data["gaps"], row)
    elif action == "evidence":
        required(fields, "evidence", "evidence_date", "evidence_owner")
        gap = item(data["gaps"], fields.get("target"))
        try:
            date.fromisoformat(fields["evidence_date"])
        except ValueError as exc:
            raise IntakeError("Enter an ISO evidence date.") from exc
        gap.update(evidence=fields["evidence"], evidence_date=fields["evidence_date"],
                   evidence_owner=fields["evidence_owner"], verification="Evidence under review")
    elif action == "verify":
        required(fields, "reason")
        gap = item(data["gaps"], fields.get("target"))
        if not gap["evidence"]:
            raise IntakeError("Attach an evidence reference before deciding.")
        gap.update(verification="Verified" if fields.get("decision") == "accept" else "Unverified",
                   verification_reason=fields["reason"], verification_actor=identity)
    elif action == "submit":
        required(fields, "reviewer")
        if not data["baseline"] or not data["source_text"] or not data["obligations"]:
            raise IntakeError("Pin readable source text and a baseline and record obligations before submitting.")
        if any(row["state"] == "Needs review" and not row.get("triage") for row in data["obligations"]):
            raise IntakeError("Disposition every unresolved draft before submitting.")
        if any(row["blocking"] == "yes" and not row.get("information_owner")
               for row in data["dependencies"] + data["dates"]):
            raise IntakeError("Assign an owner to each unresolved dependency or date.")

        data.update(state="In Compliance review", reviewer=fields["reviewer"], compliance=None, product_approval=None)
    elif action == "compliance":
        required(fields, "reason")
        if data["reviewer"] != identity:
            raise IntakeError("This review is assigned to a different reviewer.")
        if data["state"] != "In Compliance review":
            raise IntakeError("Submit this revision to Compliance first.")
        if fields.get("decision") not in {"approve", "return"}:
            raise IntakeError("Choose approve or return.")
        if fields.get("decision") == "return":
            data.update(state="Returned", return_reason=fields["reason"], returned_by=identity, returned_at=utc_stamp())
        else:
            issues = blockers(data)
            if issues:
                raise IntakeError(" ".join(issues))
            if not data["dates"] and not fields.get("date_disposition", "").strip():
                raise IntakeError("Record a date disposition, even when no scoped date applies.")
            data.update(state="Compliance approved", compliance={
                "actor": identity, "reason": fields["reason"],
                "date_disposition": fields.get("date_disposition") or "Reviewed recorded dates",
            })
    elif action == "story":
        required(fields, "title", "description", "acceptance_criteria", "owner", "verification_method")
        gap = item(data["gaps"], fields.get("gap_id"))
        story = {key: fields.get(key, "") for key in
                 ("title", "description", "expected_behavior", "acceptance_criteria", "owner", "verification_method",
                  "dependencies", "due_date", "date_reason", "type", "behavior_basis", "behavior_quote")}
        story["type"] = story["type"] or "Implementation"
        story["expected_behavior"] = story["expected_behavior"] or story["description"]
        story["behavior_basis"] = story["behavior_basis"] or "Product decision"
        story["behavior_author"] = identity
        story["scope"] = f'{data["entity"]} / {data["product"]}' 
        if story["behavior_basis"] not in {"Product decision", "Sourced obligation"}:
            raise IntakeError("Choose the source of the expected behavior.")
        linked = item(data["obligations"], str(gap["obligation"]))
        story["behavior_issue"] = (
            "Cite a confirmed obligation before approving this sourced behavior."
            if story["behavior_basis"] == "Sourced obligation" and (linked["state"] != "Confirmed"
               or not story["behavior_quote"] or story["behavior_quote"] != linked["quote"]) else ""
        )
        story.update(gap_id=gap["id"], status="Draft", needs_review=False, source_url=f"/sources/{data['source_id']}")
        if fields.get("target"):
            existing = item(data["stories"], fields["target"])
            if existing.get("superseded"):
                raise IntakeError("Choose an active story.")
            existing.update(story)
        else:
            append(data["stories"], story)
        data["product_approval"] = None
        data["state"] = "Compliance approved" if data["compliance"] else "Draft"
    elif action in {"group", "split_story"}:
        required(fields, "target", "title")
        story = item(data["stories"], fields["target"])
        if action == "group":
            required(fields, "second")
            second = item(data["stories"], fields["second"])
            if second is story or story.get("superseded") or second.get("superseded"):
                raise IntakeError("Choose two distinct active stories.")
            combined = {**story, "title": fields["title"], "status": "Draft", "needs_review": True}
            combined["linked_gaps"] = list(dict.fromkeys(
                story.get("linked_gaps", [story["gap_id"]]) + second.get("linked_gaps", [second["gap_id"]])
            ))
            story["superseded"] = second["superseded"] = True
            append(data["stories"], combined)
        else:
            required(fields, "second_title")
            if story.get("superseded"):
                raise IntakeError("Choose an active story.")
            story["superseded"] = True
            for title in (fields["title"], fields["second_title"]):
                append(data["stories"], {**story, "title": title, "superseded": False, "needs_review": True})
        data.update(state="Compliance approved" if data["compliance"] else "Draft", product_approval=None)
    elif action == "product_submit":
        if not data["compliance"] or not active_stories(data):
            raise IntakeError("Current Compliance approval and at least one story are required.")
        data.update(state="In Product review", product_approval=None)
    elif action == "product":
        required(fields, "reason")
        if data["state"] != "In Product review" or not data["compliance"]:
            raise IntakeError("Submit the batch for Product review after Compliance approval.")
        for story in active_stories(data):
            if story.get("behavior_issue"):
                raise IntakeError(f"Story {story['id']}: {story['behavior_issue']}")
            if story.get("needs_review"):
                raise IntakeError("Review and save each changed story before approving the batch.")
            required(story, "title", "description", "acceptance_criteria", "owner", "verification_method")
            if story["due_date"] and not any(
                row["value"] == story["due_date"] and row["blocking"] == "no" for row in data["dates"]
            ):
                raise IntakeError("Record this date in the assessment before approval.")
            if story["due_date"]:
                due = next(row for row in data["dates"] if row["value"] == story["due_date"] and row["blocking"] == "no")
                story["date_basis"] = {"kind": due["kind"], "record": due["id"],
                                       "author": due.get("actor"), "quotation": due["quote"]}
            if not story["due_date"] and not story["date_reason"]:
                raise IntakeError("Record why an unknown story date is nonblocking.")
        data.update(state="Product approved", product_approval={"actor": identity, "reason": fields["reason"]})
    elif action == "draft_from_gap":
        gap = item(data["gaps"], fields.get("gap_id"))
        obligation = item(data["obligations"], str(gap["obligation"]))
        if not data["compliance"] or obligation["state"] != "Confirmed":
            raise IntakeError("Approve the scope and linked obligation before drafting.")
        append(data["stories"], {
            "gap_id": gap["id"], "title": f"Review {gap['feature']}", "owner": gap["owner"],
            "description": gap["next_action"], "expected_behavior": obligation["action"],
            "acceptance_criteria": "", "type": "Implementation",
            "scope": f"{data['entity']} / {data['product']}",
            "behavior_basis": "Sourced obligation", "behavior_quote": obligation["quote"],
            "behavior_author": identity, "needs_review": True,
            "source_url": f"/sources/{data['source_id']}", "status": "Draft", "due_date": "",
            "date_reason": "", "verification_method": "", "dependencies": "",
        })
        data.update(state="Compliance approved", product_approval=None)
    elif action in {"export_report", "export_csv"}:
        from os import environ
        require_product = action == "export_csv" or environ.get("RBI_REPORT_PRODUCT_APPROVAL") == "1"
        if not data["compliance"] or (require_product and not data["product_approval"]):
            raise IntakeError("Current approval is required for this export.")
        if action == "export_csv":
            from .delivery import csv_export, csv_mapping_from_env
            csv_export(active_stories(data), csv_mapping_from_env())
        append(data["exports"], {"type": action, "actor": identity})
