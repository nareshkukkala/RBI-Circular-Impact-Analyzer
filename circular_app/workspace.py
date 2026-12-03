"""Server-rendered assessment workspace."""
from html import escape
import json
import re

from .sources import IntakeError
from .workflow import blockers


ACTIONS = {
    "repin": ("Review a new source version", "analyst", ["source_id*", "reason*"]),
    "revise": ("Revise profile and baseline", "analyst", ["profile", "baseline", "profile_pin", "baseline_pin"]),
    "generate": ("Propose obligations from source", "analyst", []),
    "generate_model": ("Propose with configured model", "analyst", []),
    "obligation": ("Add a cited obligation", "analyst", ["target", "quote*", "action*", "actor", "condition", "exception", "locator"]),
    "split": ("Split an obligation", "analyst", ["target*", "quote*", "claim*", "second_quote*", "second_claim*"]),
    "merge": ("Merge two obligations", "analyst", ["target*", "second*", "quote*", "claim*"]),
    "triage": ("Triage a proposed obligation", "analyst",
               ["target*", "decision:Ready for review|Needs information|Exclude proposal", "reason*", "information_owner"]),
    "disposition": ("Review obligation and applicability", "compliance",
                    ["target*", "decision:Confirmed|Rejected|Needs review",
                     "applicability:Needs review|Applicable|Conditionally applicable|Not applicable", "reason*"]),
    "dependency": ("Record or revise a document dependency", "analyst compliance",
                   ["target", "kind:Amends|Supersedes|Clarifies|Extends|Annexure|Source coverage", "value", "linked_source", "quote", "reason*", "information_owner", "blocking:yes|no"]),
    "date": ("Record or revise a date", "analyst compliance",
             ["target", "kind:Publication|Effective|Implementation|Reporting|Internal", "value", "trigger_date", "quote", "reason*", "information_owner", "blocking:yes|no"]),
    "gap": ("Map or revise a gap", "analyst product",
            ["target", "obligation*", "feature*", "owner*", "reason*", "next_action*", "destination:Existing feature|New feature|Manual process|Partner-owned work", "excerpt",
             "classification:Covered in baseline|Partially covered|Missing from baseline|Conflicts with baseline|Insufficient evidence|Not applicable", "blocking:no|yes"]),
    "evidence": ("Submit implementation evidence", "analyst product", ["target*", "evidence*", "evidence_owner*", "evidence_date*"]),
    "verify": ("Review implementation evidence", "compliance", ["target*", "decision:accept|reject", "reason*"]),
    "submit": ("Submit for Compliance review", "analyst", ["reviewer*"]),
    "compliance": ("Decide Compliance scope", "compliance", ["decision:approve|return", "reason*", "date_disposition"]),
    "story": ("Draft or edit a delivery story", "analyst product",
              ["target", "gap_id*", "title*", "type", "description*", "expected_behavior",
               "behavior_basis:Product decision|Sourced obligation", "behavior_quote", "acceptance_criteria*",
               "owner*", "dependencies", "verification_method*", "due_date", "date_reason"]),
    "group": ("Group two stories", "analyst product", ["target*", "second*", "title*"]),
    "split_story": ("Split a story", "analyst product", ["target*", "title*", "second_title*"]),
    "product_submit": ("Submit batch for Product review", "analyst product", []),
    "product": ("Approve delivery batch", "product", ["reason*"]),
    "export_report": ("Export approved assessment", "analyst compliance product", []),
    "preview_csv": ("Preview Jira-ready CSV", "analyst product", []),
    "export_csv": ("Export Jira-ready CSV", "analyst product", []),
    "draft_from_gap": ("Draft from an approved gap", "analyst product", ["gap_id*"]),
}

GROUPS = (
    ("Source review", ("obligations", "dependencies", "dates"), ("repin", "generate", "generate_model", "obligation", "split", "merge", "triage", "disposition", "dependency", "date")),
    ("Gap matrix", ("gaps",), ("revise", "gap", "evidence", "verify")),
    ("Story editor", ("stories",), ("draft_from_gap", "story", "group", "split_story", "product_submit", "product", "preview_csv", "export_csv")),
    ("Approval and history", ("exports",), ("submit", "compliance", "export_report")),
)
MULTILINE = {"profile", "baseline", "quote", "description", "acceptance_criteria", "excerpt", "reason", "second_quote", "claim", "second_claim", "document", "features", "expected_behavior", "behavior_quote"}


def field(spec):
    name, separator, options = spec.partition(":")
    required = name.endswith("*")
    name = name.rstrip("*")
    label = name.replace("_", " ").capitalize()
    if name == "target":
        label = "Existing record ID" if required else "Existing record ID (blank to add)"
    flag = " required" if required else ""
    if separator:
        values = "".join(f"<option>{escape(value)}</option>" for value in options.split("|"))
        control = f'<select name="{name}">{values}</select>'
    elif name in MULTILINE:
        control = f'<textarea name="{name}" rows="3" maxlength="30000"{flag}></textarea>'
    else:
        control = f'<input name="{name}" maxlength="300"{flag}>'
    return f'<label>{label}{control}</label>'


def form(url, csrf, label, fields, revision=None):
    fields_html = "".join(field(spec) for spec in fields)
    guard = "" if revision is None else f'<input type="hidden" name="revision" value="{revision}">'
    return (
        f'<form method="post" action="{url}"><input type="hidden" name="token" value="{csrf}">'
        f'{guard}{fields_html}<button>{escape(label)}</button></form>'
    )


def register_link():
    return '<p><a href="/assessments">Open assessment workspace</a></p>'


def workspace_selector(choices, selected, csrf, error=""):
    """Render a user-visible workspace choice without making it a grant."""
    if len(choices) < 2:
        return ""
    options = "".join(
        f'<option value="{escape(item["workspace_key"])}"'
        f'{" selected" if item["workspace_key"] == selected else ""}>'
        f'{escape(item["workspace_key"])} · {escape(item["role"])}</option>'
        for item in choices
    )
    alert = f'<span role="alert" class="workspace-error">{escape(error)}</span>' if error else ""
    return (
        '<div class="workspace-picker"><form method="post" action="/workspace/select">'
        f'<input type="hidden" name="token" value="{escape(csrf)}">'
        '<label for="workspace-key">Workspace</label>'
        f'<select id="workspace-key" name="workspace_key">{options}</select>'
        '<button type="submit">Use workspace</button>'
        f'{alert}</form></div>'
    )


def register(flow, sources, actor, csrf, filters, records=None, catalog=None, membership_settings=False,
             jira_settings_access=False, context=None):
    rows = []
    query = filters.get("q", "").casefold().strip()
    state = filters.get("state", "")
    issuer = filters.get("issuer", "")
    gap_kind = filters.get("gap", "")
    deadline = filters.get("deadline", "")
    exact = {key: filters.get(key, "").strip() for key in ("entity", "product", "owner", "reference")}
    source_by_id = {source["id"]: source for source in sources}
    for record in flow.records(context=context) if records is None else records:
        data = record["data"]
        source = source_by_id.get(data["source_id"])
        if issuer and (not source or source["publisher"] != issuer):
            continue
        values = {key: data[key] for key in ("entity", "product", "owner")}
        values["reference"] = (source["reference"] or "") if source else ""
        if any(value and value.casefold() != values[key].casefold() for key, value in exact.items()):
            continue
        if state and data["state"] != state:
            continue
        if gap_kind and not any(row["classification"].casefold() == gap_kind.casefold() for row in data["gaps"]):
            continue
        if deadline and not any(row["value"] == deadline for row in data["dates"]):
            continue
        if query and not any(query in str(value).casefold() for value in
                             (data["entity"], data["product"], data["owner"],
                              source["reference"] if source else "", source["title"] if source else "")):
            continue
        problems = blockers(data)
        deadlines = ", ".join(f"{row['kind']}: {row['value'] or 'Unknown'}" for row in data["dates"])
        identity = record["assessment"]
        rows.append(
            f'<tr><td><a href="/assessments/{identity}">{escape(data["entity"])} / {escape(data["product"])}</a>'
            f'</td><td>{escape(data["owner"])}</td><td>{escape(data["state"])}</td>'
            f'<td>{escape("; ".join(problems) or "None")}</td><td>{escape(deadlines or "Unknown")}</td></tr>'
        )
    table = (
        '<div class="table"><table><thead><tr><th>Scope</th><th>Owner</th><th>State</th>'
        '<th>Review blockers</th><th>Dates</th></tr></thead><tbody>' + "".join(rows) + '</tbody></table></div>'
        if rows else "<p>No assessments match.</p>"
    )
    search = (
        f'<form method="get"><label>Search assessments<input name="q" value="{escape(query)}"></label>'
        f'<label>Issuer<input name="issuer" value="{escape(issuer)}"></label>'
        f'<label>State<input name="state" value="{escape(state)}"></label>'
        f'<label>Gap classification<input name="gap" value="{escape(gap_kind)}"></label>'
        f'<label>Deadline<input type="date" name="deadline" value="{escape(deadline)}"></label>'
        + "".join(f'<label>{key.capitalize()}<input name="{key}" value="{escape(value)}"></label>'
                  for key, value in exact.items())
        + '<button>Filter</button></form>' 
    )
    create = ""
    if actor == "analyst" and sources and records is None:
        choices = "".join(
            f'<option value="{s["id"]}">{escape(s["title"] or s["reference"] or "Untitled source")} · v{s["version"]}</option>'
            for s in sources
        )
        create_form = form("/assessments", csrf, "Create assessment",
                           ["entity", "product", "owner", "classification", "profile", "baseline"])
        create_form = create_form.replace(
            '<label>Entity', f'<label>Source version<select name="source_id" required>{choices}</select></label><label>Entity', 1
        )
        if catalog:
            selects = []
            for kind in ("profile", "baseline"):
                options = "".join(
                    f'<option value="{row["id"]}:{row["version"]}">'
                    f'{escape(row["data"].get("name") or row["data"]["entity"])} / '
                    f'{escape(row["data"]["product"])} · v{row["version"]}</option>'
                    for row in catalog.list(kind, context=context)
                )
                selects.append(f'<label>Saved {kind}<select name="{kind}_pin">'
                               f'<option value="">Enter manually</option>{options}</select></label>')
            create_form = create_form.replace('<label>Entity', "".join(selects) + '<label>Entity', 1)
        create = f"<section><h2>New assessment</h2>{create_form}</section>"
    metrics = "".join(f"<dt>{escape(label)}</dt><dd>{value}</dd>" for label, value in (flow.scorecard(context=context) if records is None else {"Visible assessments": len(records)}).items())
    settings = ('<p><a href="/catalog">Profiles and baselines</a> · <a href="/pilot">Pilot scorecard</a>'
                + (' · <a href="/settings/memberships">Workspace Settings</a>' if membership_settings else '')
                + (' · <a href="/settings/jira">Jira sandbox</a>' if jira_settings_access else '')
                + '</p>'
                if records is None else "")
    return (f'<p>Workspace role <strong>{escape(actor)}</strong></p>{settings}'

            f'<section>{search}{table}</section>{create}'
            f'<section><h2>Local workflow counts</h2><dl>{metrics}</dl>'
            '<p>Benchmark and time-savings metrics require pilot data.</p></section>')


def membership_settings(memberships, csrf, error="", audit_events=()):
    """Render the administrative membership surface without exposing raw claims."""
    alert = f'<p role="alert" class="error">{escape(error)}</p>' if error else ""
    rows = []
    for item in memberships:
        grants = "Workspace-wide" if item.entities is None else ", ".join(sorted(item.entities))
        action = "deactivate" if item.active else "reactivate"
        button = "Deactivate" if item.active else "Reactivate"
        rows.append(
            f'<tr><td>{item.id}</td><td><code>{escape(item.identity_ref)}</code></td>'
            f'<td>{escape(item.issuer)}</td><td>{escape(item.role)}</td><td>{escape(grants)}</td>'
            f'<td>{"Active" if item.active else "Inactive"}</td><td>{item.version}</td><td>'
            f'<form method="post" action="/settings/memberships" style="display:inline">'
            f'<input type="hidden" name="token" value="{escape(csrf)}">'
            f'<input type="hidden" name="action" value="{action}">'
            f'<input type="hidden" name="membership_id" value="{item.id}">'
            f'<input name="reason" required maxlength="2000" placeholder="Reason" aria-label="Reason for {action}">'
            f'<button>{button}</button></form></td></tr>'
        )
    role_options = "".join(f'<option value="{role}">{role.capitalize()}</option>' for role in ("analyst", "compliance", "product", "operations", "audit"))
    table = (
        '<div class="table"><table><thead><tr><th>ID</th><th>Identity reference</th><th>Issuer</th>'
        '<th>Role</th><th>Grants</th><th>State</th><th>Version</th><th>Action</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>' if rows else '<p>No memberships have been assigned.</p>'
    )
    audits = "".join(
        f'<tr><td>{row["id"]}</td><td>{escape(row["action"])}</td><td>{row["membership_id"]}</td>'
        f'<td><code>{escape(row["identity_ref"])}</code></td><td>{escape(row["actor_ref"])}</td>'
        f'<td>{escape(row["reason"])}</td><td>{escape(row["created_at"])}</td></tr>'
        for row in audit_events
    )
    audit_table = (
        '<div class="table"><table><thead><tr><th>Event</th><th>Action</th><th>Membership</th>'
        '<th>Identity reference</th><th>Actor</th><th>Reason</th><th>Created</th></tr></thead>'
        f'<tbody>{audits}</tbody></table></div>' if audits else '<p>No membership audit events yet.</p>'
    )
    return (
        '<p><a href="/assessments">Back to assessments</a></p>' + alert +
        '<section><h2>Current memberships</h2>' + table + '</section>'
        '<section><h2>Membership audit history</h2>' + audit_table + '</section>'
        '<section><h2>Add pre-created Cognito identity</h2>'
        '<p class="muted">Enter a Cognito subject or an existing stable identity reference. Leave entity grants blank for workspace-wide access.</p>'
        '<form method="post" action="/settings/memberships">'
        f'<input type="hidden" name="token" value="{escape(csrf)}">'
        '<input type="hidden" name="action" value="add">'
        '<label>Identity or stable reference<input name="identity" required maxlength="256"></label>'
        '<label>Issuer<input name="issuer" required maxlength="512" placeholder="https://cognito-idp.ap-south-1.amazonaws.com/..." ></label>'
        f'<label>Role<select name="role">{role_options}</select></label>'
        '<label>Entity grants<input name="entities" maxlength="3000" placeholder="Payments, Lending"></label>'
        '<label>Reason<textarea name="reason" required maxlength="2000" rows="3"></textarea></label>'
        '<button>Add membership</button></form></section>'
        '<section><h2>Update membership grants</h2>'
        '<form method="post" action="/settings/memberships">'
        f'<input type="hidden" name="token" value="{escape(csrf)}">'
        '<input type="hidden" name="action" value="update">'
        '<label>Membership ID<input name="membership_id" required inputmode="numeric"></label>'
        f'<label>Role<select name="role">{role_options}</select></label>'
        '<label>Entity grants<input name="entities" maxlength="3000" placeholder="Leave blank for workspace-wide"></label>'
        '<label>Reason<textarea name="reason" required maxlength="2000" rows="3"></textarea></label>'
        '<button>Update grants</button></form></section>'
    )


def jira_settings(status, audits, csrf, error="", mapping=None):
    """Render only normalized Jira metadata, opaque references, and safe diagnostics."""
    alert = f'<p role="alert" class="error">{escape(error)}</p>' if error else ""
    if status:
        diagnostics = status.get("diagnostics") or []
        diagnostic_rows = "".join(
            f'<li><code>{escape(str(item.get("code", "unknown")))}</code>: '
            f'{escape(str(item.get("message", "Unavailable")))}'
            f'{(" · Permissions: " + escape(", ".join(str(value) for value in item.get("permissions", [])))) if isinstance(item.get("permissions"), list) else ""}</li>'
            for item in diagnostics if isinstance(item, dict)
        ) or "<li>No diagnostics recorded.</li>"
        current = (
            f'<dl><dt>Site</dt><dd>{escape(status.get("site", ""))}</dd>'
            f'<dt>Project</dt><dd>{escape(status.get("project_key", ""))} '
            f'({escape(status.get("project_id") or "not canonicalized")})</dd>'
            f'<dt>Issue type</dt><dd>{escape(status.get("issue_type", ""))} '
            f'({escape(status.get("issue_type_id") or "not canonicalized")})</dd>'
            f'<dt>Secret reference</dt><dd><code>{escape(status.get("secret_reference", ""))}</code></dd>'
            f'<dt>Credential version</dt><dd>{escape(status.get("credential_version") or "not validated")}</dd>'
            f'<dt>Validated at</dt><dd>{escape(status.get("validated_at") or "Not validated")}</dd>'
            f'<dt>State</dt><dd>{escape(status.get("validation_state", "unknown"))} · '
            f'{"Enabled" if status.get("enabled") else "Disabled"}</dd></dl>'
            f'<h3>Diagnostics</h3><ul>{diagnostic_rows}</ul>'
        )
        controls = (
            '<form method="post" action="/settings/jira" style="display:inline">'
            f'<input type="hidden" name="token" value="{escape(csrf)}">'
            '<input type="hidden" name="action" value="validate"><button>Validate current target</button></form> '
            '<form method="post" action="/settings/jira" style="display:inline">'
            f'<input type="hidden" name="token" value="{escape(csrf)}">'
            '<input type="hidden" name="action" value="enable"><button>Enable</button></form> '
            '<form method="post" action="/settings/jira" style="display:inline">'
            f'<input type="hidden" name="token" value="{escape(csrf)}">'
            '<input type="hidden" name="action" value="disable"><button>Disable</button></form>'
        )
    else:
        current = "<p>No Jira sandbox configuration has been saved.</p>"
        controls = ""
    mapping_summary = "<p>No workspace mapping revision has been saved; the configured environment mapping will be captured as the initial revision on preview.</p>"
    if mapping:
        mapping_summary = (
            f'<dl><dt>Mapping revision</dt><dd>{escape(str(mapping.get("revision", "")))}</dd>'
            f'<dt>Source</dt><dd>{escape(str(mapping.get("source", "")))}</dd>'
            f'<dt>Fields</dt><dd><code>{escape(json.dumps(mapping.get("mapping", {}), sort_keys=True))}</code></dd></dl>'
        )
    audit_rows = "".join(
        f'<tr><td>{escape(str(row.get("created_at", "")))}</td><td>{escape(row.get("action", ""))}</td>'
        f'<td>{escape(row.get("outcome", ""))}</td><td>{escape(row.get("code", ""))}</td>'
        f'<td>{escape(row.get("actor_ref", ""))}</td></tr>' for row in audits
    ) or '<tr><td colspan="5">No integration audit events yet.</td></tr>'
    return (
        '<p><a href="/assessments">Assessments</a></p>' + alert +
        '<section><h2>Jira sandbox status</h2>' + current + controls + '</section>'
        '<section><h2>Workspace field mapping</h2>' + mapping_summary +
        '<p class="muted">Only custom-field IDs and supported story field names are accepted. Saving creates an immutable revision.</p>'
        '<form method="post" action="/settings/jira">'
        f'<input type="hidden" name="token" value="{escape(csrf)}"><input type="hidden" name="action" value="save_mapping">'
        '<label>Custom field mapping (JSON)<textarea name="mapping" rows="4" maxlength="12000" placeholder="{&quot;customfield_10001&quot;:&quot;owner&quot;}"></textarea></label>'
        '<button>Save mapping revision</button></form></section>'
        '<section><h2>Save a new target revision</h2>'
        '<p class="muted">Use an approved HTTPS Atlassian sandbox site and an opaque provider secret reference. Raw credentials are never entered here.</p>'
        '<form method="post" action="/settings/jira">'
        f'<input type="hidden" name="token" value="{escape(csrf)}"><input type="hidden" name="action" value="save">'
        '<label>HTTPS Atlassian site<input name="site" required maxlength="255" placeholder="https://sandbox.atlassian.net"></label>'
        '<label>Project key<input name="project_key" required maxlength="30"></label>'
        '<label>Issue type<input name="issue_type" required maxlength="128" placeholder="Story or issue type ID"></label>'
        '<label>Opaque secret reference<input name="secret_reference" required maxlength="256"></label>'
        '<button>Save disabled revision</button></form></section>'
        '<section><h2>Audit history</h2><div class="table"><table><thead><tr><th>Created</th><th>Action</th><th>Outcome</th><th>Code</th><th>Actor</th></tr></thead>'
        f'<tbody>{audit_rows}</tbody></table></div></section>'
    )


def record_list(rows, dataset=""):
    if not rows:
        return "<p>No records yet.</p>"
    return "".join(
        (f'<article id="gap-{row["id"]}">' if dataset == "gaps" else "<article>") + "<h3>Record " + str(row["id"]) + "</h3><dl>" + "".join(
            f'<dt>{escape(key.replace("_", " ").capitalize())}</dt><dd>{escape(str(value))}</dd>'
            for key, value in row.items() if key != "id" and value not in (None, "")
        ) + "</dl></article>" for row in rows
    )


def detail(records, actor, csrf, error="", requested=None, store=None, context=None):
    latest = records[0]
    record = next((row for row in records if row["revision"] == requested), latest)
    data = record["data"]
    identifier, rev = record["assessment"], record["revision"]
    editable = latest["revision"] == rev
    links = (
        f'<p><a href="/assessments">All assessments</a> · '
        f'<a href="/sources/{data["source_id"]}">View source v{data["source_version"]}</a></p>'
    )
    summary = (
        f'<p>{escape(data["entity"])} / {escape(data["product"])} · Revision {rev} · '
        f'{escape(data["state"])} · Role {escape(actor)}'
        f'{" · Historical view" if not editable else ""}</p>'
    )
    issues = blockers(data)
    blocker_rows = []
    for dependency in data["dependencies"]:
        if dependency.get("blocking") != "yes":
            continue
        candidate_status = dependency.get("candidate_status")
        status = "unresolved" + (f" ({candidate_status})" if candidate_status else "")
        detail = f" — owner: {dependency.get('information_owner') or 'Unassigned'}; status: {status}"
        quote = f"<blockquote><pre>{escape(dependency['quote'])}</pre></blockquote>" if dependency.get("quote") else ""
        blocker_rows.append(f"<li>{escape(dependency['kind'])} {escape(str(dependency.get('value') or ''))}"
                            f"{escape(detail)}{quote}</li>")
    issues_html = ("<ul>" + "".join(f"<li>{escape(issue)}</li>" for issue in issues)
                   + "".join(blocker_rows) + "</ul>") if issues else ""
    error_html = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    pins = " · ".join(
        f"{kind.capitalize()} {pin['id']} v{pin['version']}" for kind in ("profile", "baseline")
        if (pin := data.get(kind + "_snapshot"))
    )
    snapshot = (f'<details><summary>Pinned profile and baseline</summary><p>{escape(pins)}</p><p>{escape(data["classification"])}</p>'

                f'<pre>{escape(data["profile"])}</pre><pre>{escape(data["baseline"])}</pre></details>')
    approval_summary = ""
    if data.get("reviewer"):
        approval_summary = f'<p>Assigned Compliance reviewer: {escape(data["reviewer"])}</p>'
    if data.get("return_reason"):
        approval_summary += f'<p>Compliance return: {escape(data["return_reason"])}</p>'
    for label, decision in (("Compliance", data["compliance"]), ("Product", data["product_approval"])):
        if decision:
            approval_summary += f'<p>{label} approval · {escape(decision["actor"])} · {escape(decision["reason"])}</p>'
    output = [links, summary, error_html, issues_html, approval_summary, snapshot]
    for title, datasets, actions in GROUPS:
        output.append(f"<section><h2>{title}</h2>")
        if title == "Source review":
            source = data["source_text"]
            if source:
                output.append(
                    '<details><summary>Pinned source text</summary>'
                    f'<pre>{escape(source[:60000])}</pre>'
                    + ('<p>Showing the first 60,000 characters.</p>' if len(source) > 60000 else '')
                    + '</details>'
                )
            candidates = {key: data.get(key, []) for key in ("candidate_dates", "candidate_references",
                                                              "post_approval_proposals", "generation_runs")}
            if any(candidates.values()):
                output.append(f'<details><summary>Candidate dates and references</summary><pre>{escape(json.dumps(candidates, indent=2))}</pre></details>')
        for dataset in datasets:
            output.append(f"<h3>{dataset.replace('_', ' ').capitalize()}</h3>{record_list(data[dataset], dataset)}")
        if editable:
            for action in actions:
                label, roles, fields = ACTIONS[action]
                if actor in roles.split():
                    output.append(f'<details><summary>{escape(label)}</summary>' +
                                  form(f"/assessments/{identifier}/{action}", csrf, label, fields, rev) + '</details>')
        output.append("</section>")
    if actor == "product" and editable:
        output.append(jira_controls(identifier, rev, csrf, data["jira"], store=store, context=context))
    entries = "".join(
        f'<li><a href="?revision={r["revision"]}">Revision {r["revision"]}</a>'
        f' · {escape(r["event"])} · {escape(r["actor"])} · {escape(r["created"])} UTC</li>'
        for r in records
    )
    previous = next((row["data"] for row in records if row["revision"] == rev - 1), None)
    changes = ("<p>Changed since prior revision: " + escape(", ".join(
        key.replace("_", " ") for key in data if data[key] != previous.get(key)
    ) or "No content changes") + ".</p>") if previous else ""
    output.append(f"<section><h2>Revision history</h2>{changes}<ol>{entries}</ol></section>")
    return "".join(output)


def jira_controls(identifier, revision, csrf, attempts, store=None, context=None):
    from .delivery import DeliveryError, jira_config_from_env

    history = "".join(
        f"<li>Story {escape(key)}: {escape(row['status'])} {escape(row.get('key') or '')}"
        + (" · Review required after assessment change" if row.get("requires_review") else "")
        + "</li>" for key, row in attempts.items()
    )
    body = f"<section><h2>Jira Cloud handoff</h2><ul>{history}</ul>"
    if store is not None:
        with store.connect() as db:
            durable = db.execute(
                """SELECT i.intent_id, i.story_id, i.marker, a.attempt_id, a.created_at,
                          o.status AS outcome_status, o.issue_key, o.issue_url,
                          e.status AS evidence_status, e.evidence_code, e.issue_key AS evidence_issue_key,
                          COALESCE(e.status, o.status) AS display_status,
                          COALESCE(e.issue_key, o.issue_key) AS display_issue_key
                   FROM jira_creation_intent AS i
                   LEFT JOIN jira_dispatch_attempt AS a ON a.id = (
                       SELECT MAX(id) FROM jira_dispatch_attempt WHERE intent_id = i.intent_id
                   )
                   LEFT JOIN jira_dispatch_outcome AS o ON o.attempt_id = a.attempt_id
                   LEFT JOIN jira_reconciliation_evidence AS e ON e.id = (
                       SELECT MAX(id) FROM jira_reconciliation_evidence WHERE attempt_id = a.attempt_id
                   )
                   WHERE i.workspace_key = ? AND i.assessment = ?
                   ORDER BY i.id DESC""",
                (store.workspace_key, identifier),
            ).fetchall()
        if durable:
            body += "<h3>Durable handoff intents</h3><ul>"
            for row in durable:
                state = row["display_status"] or "reconciliation required"
                reference = f" · {escape(row['display_issue_key'])}" if row["display_issue_key"] else ""
                body += f"<li>Story {escape(row['story_id'])}: {escape(state)}{reference}"
                if state in {"uncertain", "held", "in_progress", "reconciliation required"}:
                    action = f"/assessments/{identifier}/jira_reconcile"
                    body += (
                        f'<form method="post" action="{action}"><input type="hidden" name="token" value="{escape(csrf)}">'
                        f'<input type="hidden" name="revision" value="{revision}"><input type="hidden" name="intent" value="{escape(row["intent_id"])}">'
                        '<button>Lookup provider evidence</button></form>'
                    )
                    body += form(
                        action, csrf, "Record hold or abandon disposition",
                        ["intent*", "decision:hold|abandon", "rationale*"], revision,
                    ).replace('name="intent"', f'name="intent" value="{escape(row["intent_id"])}"', 1)
                body += "</li>"
            body += "</ul>"
    body += (
        '<details><summary>Preview and validate approved batch mapping</summary>'
        + form(f"/assessments/{identifier}/jira_mapping_preview", csrf,
               "Preview and validate approved mapping", [], revision)
        + '</details>'
    )
    try:
        config = jira_config_from_env()
    except DeliveryError as exc:
        return body + f"<p>{escape(str(exc))}</p></section>"
    if not config:
        return body + "<p>Direct Jira is disabled. Approved CSV export is available above.</p></section>"
    for action, label in (("jira_preview", "Preview Jira payload"), ("jira_create", "Create Jira issue"),
                          ("jira_batch", "Dispatch approved batch and retry definite failures")):
        body += f'<details><summary>{label}</summary>' + form(
            f"/assessments/{identifier}/{action}", csrf, label,
            (["snapshot*", "idempotency_key"] if action == "jira_batch" else
             ["snapshot*", "story*", "idempotency_key"] if action == "jira_create" else ["story*"]), revision
        ) + "</details>"
    return body + "</section>"


def settings(catalog, role, csrf, error="", context=None):
    result = ['<p><a href="/assessments">Assessments</a></p>']
    if error:
        result.append(f'<p role="alert" class="error">{escape(error)}</p>')
    for kind in ("profile", "baseline"):
        result.append(f"<section><h2>Saved {kind}s</h2><ul>")
        for row in catalog.list(kind, context=context):
            name = row["data"].get("name") or row["data"]["entity"]
            result.append(f'<li>{escape(name)} · ID {row["id"]} · Version {row["version"]}</li>')
        result.append("</ul>")
        if role in ({"analyst"} if kind == "profile" else {"analyst", "product"}):
            fields = (["record_id", "expected", "entity*", "product*", "owner*", "classification*",
                       "business_model", "role", "partner", "profile"] if kind == "profile"
                      else ["record_id", "expected", "name*", "product*", "owner*", "format:markdown|manual", "features", "document"])
            result.append(form(f"/catalog/{kind}", csrf, f"Save {kind} version", fields))
            if kind == "baseline":
                pdf_fields = "".join(field(spec) for spec in fields if spec not in {"document", "format:markdown|manual"})
                result.append(
                    f'<form method="post" action="/catalog/baseline_pdf" enctype="multipart/form-data">'
                    f'<input type="hidden" name="token" value="{csrf}">{pdf_fields}'
                    '<label>PDF baseline<input type="file" accept=".pdf,application/pdf" name="pdf" required></label>'
                    '<button>Save PDF baseline version</button></form>'
                )
        result.append("</section>")
    return "".join(result)


def pilot_page(pilot, role, csrf, error="", activity=None, context=None):
    from .pilot import MEASURES

    options = "|".join(MEASURES)
    report = pilot.scorecard(context=context)
    if activity is not None:
        report["workspace_activity"] = activity
    scorecard = escape(json.dumps(report, ensure_ascii=False, indent=2))
    names = "".join(f"<dt>{escape(key)}</dt><dd>{escape(item['label'])}</dd>"
                    for key, item in MEASURES.items())
    add = form("/pilot", csrf, "Record measurement", [
        "benchmark*", "segment*", f"metric:{options}", "issuer", "quality", "track", "blocker",
        "numerator", "denominator", "manual_seconds", "assisted_seconds", "source_pages", "baseline_pages",
    ]) if role in {"product", "compliance"} else ""
    alert = f'<p role="alert" class="error">{escape(error)}</p>' if error else ""
    return (f'<p><a href="/assessments">Assessments</a> · '
            f'<a href="/pilot/release-checklist">Pilot release checklist</a></p>{alert}'
            f'<section><h2>Observed results</h2><pre>{scorecard}</pre></section>'
            f'<section><h2>Record pilot metadata</h2>{add}<details>'
            f'<summary>Measure definitions</summary><dl>{names}</dl></details></section>')


def release_checklist_page(scenarios, role, csrf, error="", context=None, security=None,
                           recovery_performance=None, manifest_id=None, version=None,
                           security_manifest_id=None, security_version=None,
                           recovery_performance_id=None, pilot_release=None, decision_id=None):
    """Render a bounded scenario checklist without source or claim content."""
    manifests = scenarios.manifests(context=context)
    checklist = scenarios.checklist(
        manifest_id=manifest_id, version=version, context=context, security=security,
        security_manifest_id=security_manifest_id, security_version=security_version,
        recovery_performance=recovery_performance, recovery_performance_id=recovery_performance_id,
    )
    decision = pilot_release.get(decision_id, context=context) if pilot_release and decision_id else (
        pilot_release.latest(context=context) if pilot_release else None
    )
    if decision:
        checklist["release_decision"] = decision
    report = escape(json.dumps(checklist, ensure_ascii=False, indent=2, sort_keys=True))
    alert = f'<p role="alert" class="error">{escape(error)}</p>' if error else ""
    options = "".join(
        f'<li><code>{escape(row["manifest_id"])}</code> · v{row["version"]} · {escape(row["created_at"])} UTC</li>'
        for row in manifests
    ) or '<li class="muted">No scenario manifest has been registered.</li>'
    form_html = ""
    if role in {"compliance", "product"}:
        form_html = (
            '<form method="post" action="/pilot/release-checklist">'
            f'<input type="hidden" name="token" value="{escape(csrf)}">'
            '<label for="scenario-manifest">Representative scenario manifest JSON</label>'
            '<textarea id="scenario-manifest" name="manifest" rows="8" maxlength="300000" required></textarea>'
            '<button>Validate scenario corpus</button></form>'
            '<form method="post" action="/pilot/release-checklist">'
            f'<input type="hidden" name="token" value="{escape(csrf)}">'
            '<label for="security-manifest">Security acceptance manifest JSON</label>'
            '<textarea id="security-manifest" name="security_manifest" rows="8" maxlength="500000" required></textarea>'
            '<label for="security-results">Bounded security results JSON (optional when evidence is incomplete)</label>'
            '<textarea id="security-results" name="security_results" rows="5" maxlength="500000"></textarea>'
            '<label for="provider-evidence">Validated provider evidence envelope JSON (optional)</label>'
            '<textarea id="provider-evidence" name="provider_evidence" rows="4" maxlength="10000"></textarea>'
            '<button>Record security acceptance</button></form>'
            '<form method="post" action="/pilot/release-checklist">'
            f'<input type="hidden" name="token" value="{escape(csrf)}">'
            '<label for="recovery-performance">Recovery and performance evidence JSON</label>'
            '<textarea id="recovery-performance" name="recovery_performance" rows="10" maxlength="100000" required></textarea>'
            '<button>Record recovery/performance acceptance</button></form>'
        )
    if role in {"compliance", "product", "operations"}:
        form_html += (
            '<form method="post" action="/pilot/release-checklist">'
            f'<input type="hidden" name="token" value="{escape(csrf)}">'
            '<input type="hidden" name="release_action" value="prepare">'
            '<label for="release-checklist">Complete release checklist JSON (include integration and audit status)</label>'
            '<textarea id="release-checklist" name="release_checklist" rows="8" maxlength="300000" required></textarea>'
            '<label for="release-scope">Exact release scope JSON</label>'
            '<textarea id="release-scope" name="release_scope" rows="3" maxlength="10000" required>{}</textarea>'
            '<label for="release-evidence">Evidence references JSON</label>'
            '<textarea id="release-evidence" name="release_evidence" rows="3" maxlength="30000" required>[]</textarea>'
            '<label for="release-risks">Risks JSON</label>'
            '<textarea id="release-risks" name="release_risks" rows="3" maxlength="30000">[]</textarea>'
            '<label for="rollback-criteria">Rollback criteria</label>'
            '<input id="rollback-criteria" name="rollback_criteria" maxlength="2048" required>'
            '<button>Prepare pilot release decision</button></form>'
        )
        if decision:
            decision_id_value = escape(decision["decision_id"])
            form_html += (
                '<form method="post" action="/pilot/release-checklist">'
                f'<input type="hidden" name="token" value="{escape(csrf)}"><input type="hidden" name="decision_id" value="{decision_id_value}">'
                '<label for="release-rationale">Attestation or action rationale</label>'
                '<input id="release-rationale" name="rationale" maxlength="2048" required>'
                '<button name="release_action" value="attest">Record role attestation</button>'
                '<button name="release_action" value="approve">Approve (Operations)</button>'
                '<button name="release_action" value="reject">Reject</button>'
                '<button name="release_action" value="withdraw">Withdraw</button>'
                '<button name="release_action" value="rollback">Rollback</button>'
                '<label for="external-write-stop">External-write stop recorded</label>'
                '<input id="external-write-stop" type="checkbox" name="external_write_stop" value="true">'
                '<label for="recovery-evidence">Recovery/rollback evidence JSON</label>'
                '<textarea id="recovery-evidence" name="recovery_evidence" rows="3" maxlength="20000"></textarea></form>'
                '<form method="post" action="/pilot/release-checklist">'
                f'<input type="hidden" name="token" value="{escape(csrf)}"><input type="hidden" name="decision_id" value="{decision_id_value}">'
                '<label for="exception-json">Release exception JSON</label>'
                '<textarea id="exception-json" name="exception" rows="7" maxlength="10000" required></textarea>'
                '<button name="release_action" value="exception">Record exception</button></form>'
            )
    return (
        f'<p><a href="/pilot">Pilot scorecard</a> · <a href="/assessments">Assessments</a> · '
        '<a href="/pilot/release-checklist?format=json">Download JSON checklist</a></p>'
        f'{alert}<section><h2>Release checklist</h2><pre>{report}</pre></section>'
        f'<section><h2>Registered manifests</h2><ul>{options}</ul>{form_html}</section>'
    )


def values(data):
    return {key: entries[0] for key, entries in data.items()}
