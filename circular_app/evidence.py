"""Deterministic candidate extraction. Reviewers decide what the evidence supports."""

from hashlib import sha256
import re


APPLICABILITY = ("Applicable", "Conditionally applicable", "Not applicable", "Needs review")
GAP_CLASSIFICATIONS = (
    "Covered in baseline", "Partially covered", "Missing from baseline",
    "Conflicts with baseline", "Insufficient evidence", "Not applicable",
)
EVIDENCE_STATES = ("Unverified", "Evidence under review", "Verified")
EVIDENCE_BLOCKER_CODES = frozenset({
    "unsafe_evidence", "evidence_unavailable", "evidence_malformed", "unsupported_evidence",
    "payload_too_large", "anchor_unresolved", "anchor_ambiguous", "stale_evidence",
})

_PAGE = re.compile(
    r"(?m)^Page (\d+) — (?:OCR \(verify against original\)|Extracted text|"
    r"No readable text|Text truncated)[ \t]*\n?"
)
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z])|\n[ \t]*\n+")
_MODAL = re.compile(r"\b(?:must|shall|is required to|are required to|is prohibited from|are prohibited from)\b", re.I)
_CONDITION = re.compile(r"\b(?:if|when|where|subject to|provided that)\b[^;.!?]*", re.I)
_EXCEPTION = re.compile(r"\b(?:except(?: for)?|unless|excluding)\b[^;.!?]*", re.I)
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_ABSOLUTE_DATE = re.compile(
    rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}\s+\d{{4}}|"
    rf"{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})\b", re.I,
)
_RELATIVE_DATE = re.compile(
    r"\bwithin\s+\d+\s+(?:(?:calendar|working|business)\s+)?(?:days?|weeks?|months?|years?)"
    r"(?:\s+(?:from|of|after)\s+([^;.!?]+))?", re.I,
)
_RELATION = re.compile(r"\b(amends?|amendment to|supersedes?|clarif(?:y|ies|ication of)|extends?|extension of|"
                       r"refer(?:s)? to|read with)\b", re.I)
_REFERENCE = re.compile(
    r"\b(?:RBI/[\w./-]+|NPCI/(?:UPI/)?[\w./-]+(?:\s+No\.?\s*[\w./-]+)?"
    r"|(?:circular|notification|direction)\s+(?:no\.?\s*)?[A-Z0-9][A-Z0-9./-]{1,80}"
    r"|annex(?:ure)?\s+(?:[A-Z]|\d{1,3}|[IVX]+))\b", re.I,
)
_ANNEXURE_REFERENCE = re.compile(r"\bannex(?:ure)?\s+(?:[A-Z]|\d{1,3}|[IVX]+)\b", re.I)
_ANNEXURE_HEADING = re.compile(
    r"(?im)^\s*(?:\d+(?:\.\d+)*[.)]?\s+)?annex(?:ure)?\s+([A-Z]|\d{1,3}|[IVX]+)"
    r"(?:\s*[:—-].*)?\s*$"
)


def _fold(text):
    return " ".join(text.split()).casefold()


def _normalized_with_offsets(text):
    """Normalize whitespace while retaining offsets into the pinned text."""
    normalized = []
    offsets = []
    pending_space = False
    for index, char in enumerate(text):
        if char.isspace():
            if normalized:
                pending_space = True
            continue
        if pending_space:
            normalized.append(" ")
            offsets.append(index)
            pending_space = False
        normalized.append(char)
        offsets.append(index)
    return "".join(normalized), offsets


def anchor_supported(text, quote):
    """Check literal text linkage. This says nothing about the claim's meaning."""
    return resolve_anchor(text, quote)["valid"]


def resolve_anchor(text, quote, parse_result_id=None):
    """Resolve one exact, unique quote against one pinned parse result.

    The returned identity contains no source text. It is safe to persist and
    changes whenever the parse-result pin or quote changes.
    """
    if not isinstance(text, str) or not isinstance(quote, str) or not quote.strip():
        return {"valid": False, "code": "anchor_unresolved", "anchor_id": None,
                "anchor_hash": None, "offset": None, "length": 0, "occurrences": 0}
    normalized_text, offsets = _normalized_with_offsets(text)
    normalized_quote = " ".join(quote.split())
    if not normalized_quote:
        return {"valid": False, "code": "anchor_unresolved", "anchor_id": None,
                "anchor_hash": None, "offset": None, "length": 0, "occurrences": 0}
    occurrences = []
    start = 0
    while True:
        found = normalized_text.find(normalized_quote, start)
        if found < 0:
            break
        occurrences.append(found)
        start = found + 1
    anchor_hash = sha256(normalized_quote.encode("utf-8")).hexdigest()
    if not occurrences:
        code = "anchor_unresolved"
        offset = None
        anchor_id = None
    elif len(occurrences) != 1:
        code = "anchor_ambiguous"
        offset = None
        anchor_id = None
    else:
        code = ""
        offset = offsets[occurrences[0]]
        material = f"{parse_result_id or 'unbound'}:{anchor_hash}:{offset}:{len(normalized_quote)}"
        anchor_id = f"anchor_{sha256(material.encode('utf-8')).hexdigest()[:32]}"
    return {"valid": len(occurrences) == 1, "code": code, "anchor_id": anchor_id,
            "anchor_hash": anchor_hash, "offset": offset, "length": len(normalized_quote),
            "occurrences": len(occurrences)}


def _segments(text):
    pages = list(_PAGE.finditer(text))
    regions = []
    cursor = 0
    page = None
    for marker in pages:
        regions.append((page, cursor, marker.start()))
        cursor = marker.end()
        page = int(marker[1])
    regions.append((page, cursor, len(text)))

    for page, start, end in regions:
        offset = start
        for boundary in _SENTENCE_BOUNDARY.finditer(text, start, end):
            yield from _segment(text, offset, boundary.start(), page)
            offset = boundary.end()
        yield from _segment(text, offset, end, page)


def _segment(text, start, end, page):
    exact = text[start:end]
    quote = exact.strip()
    if quote:
        offset = start + len(exact) - len(exact.lstrip())
        line = text.count("\n", 0, offset) + 1
        label = f"Page {page}, line {line}" if page else f"Line {line}"
        yield quote, label, offset


def _date_kind(prefix):
    terms = (
        ("publication", r"publish(?:ed|es|ication)?|issue(?:d| date)?"),
        ("effective", r"effective|comes? into force"),
        ("reporting", r"report(?:ing)?|submi(?:t|ssion)|file"),
        ("implementation", r"implement(?:ation)?|comply|compliance|deadline"),
        ("internal", r"internal target"),
    )
    matches = [(match.start(), kind) for kind, pattern in terms
               for match in re.finditer(rf"\b(?:{pattern})\b", prefix, re.I)]
    return max(matches)[1] if matches else "unclassified"


def extract_dates(text):
    results = []
    for quote, locator, _ in _segments(text):
        for pattern in (_ABSOLUTE_DATE, _RELATIVE_DATE):
            for match in pattern.finditer(quote):
                relative = pattern is _RELATIVE_DATE
                results.append({
                    "kind": _date_kind(quote[:match.start()]),
                    "value": None if relative else match[0],
                    "rule": match[0] if relative else None,
                    "quote": quote,
                    "locator": locator,
                    "trigger": match[1] if relative else None,
                    "state": "Needs review",
                })
    return results


def _relation_type(verb):
    stem = verb.lower()
    types = (("amend", "Amends"), ("supersed", "Supersedes"),
             ("clarif", "Clarifies"), ("exten", "Extends"))
    return next((label for prefix, label in types if stem.startswith(prefix)), "References")


def extract_references(text):
    results = []
    for quote, locator, _ in _segments(text):
        relation = _RELATION.search(quote)
        for reference in _REFERENCE.finditer(quote):
            value = reference[0].rstrip("./-")
            is_annex = value.lower().startswith("annex")
            if not is_annex and (not relation or not any(char.isdigit() for char in value)):
                continue
            results.append({
                "relation": _relation_type(relation[0]) if relation else "References",
                "reference": value,
                "quote": quote,
                "locator": locator,
                "state": "Needs review",
            })
    return results


def annexure_references(text):
    """Return unique, quoted annexure references and any matching extracted headings.

    A missing heading is reported as unconfirmed; it is not evidence that the
    referenced annexure is absent from the original publication.
    """
    headings = {}
    for match in _ANNEXURE_HEADING.finditer(text):
        headings.setdefault(normalize_annexure(match[1]), []).append(_locator_at(text, match.start()))
    results = []
    seen = set()
    for quote, locator, offset in _segments(text):
        for match in _ANNEXURE_REFERENCE.finditer(quote):
            identifier = normalize_annexure(match[0].split()[-1])
            if identifier in seen:
                continue
            seen.add(identifier)
            heading_locators = headings.get(identifier, [])
            page = heading_locators[0] if len(heading_locators) == 1 else None
            if len(heading_locators) > 1:
                status = "Unconfirmed: ambiguous extracted headings"
            elif page:
                status = "Located in extracted text"
            else:
                status = "Not located in extracted text"
            results.append({
                "identifier": identifier,
                "reference": match[0],
                "quote": quote,
                "locator": locator,
                "offset": offset + match.start(),
                "status": status,
                "heading_locator": page,
                "heading_locators": heading_locators,
            })
    return results


def normalize_annexure(value):
    value = value.strip().upper()
    if value.isdigit():
        value = str(int(value))
    return value


def _locator_at(text, offset):
    line = text.count("\n", 0, offset) + 1
    page_matches = list(_PAGE.finditer(text, 0, offset))
    page = int(page_matches[-1][1]) if page_matches else None
    return f"Page {page}, line {line}" if page else f"Line {line}"


def propose(text):
    """Offer extractive candidates while leaving unsupported fields unresolved."""
    results = []
    for quote, locator, offset in _segments(text):
        modal = _MODAL.search(quote)
        if not modal:
            continue
        actor = quote[:modal.start()].strip().lstrip("•").strip()
        action = quote[modal.start():].strip()
        condition = _CONDITION.search(quote)
        exception = _EXCEPTION.search(quote)
        dates = extract_dates(quote)
        results.append({
            "id": sha256(f"{offset}\0{quote}".encode()).hexdigest()[:16],
            "quote": quote,
            "actor": actor or None,
            "action": action,
            "locator": locator,
            "offset": offset,
            "condition": condition[0] if condition else None,
            "exception": exception[0] if exception else None,
            "date": (dates[0]["value"] or dates[0]["rule"]) if dates else None,
            "state": "Needs review",
        })
    return results


def applicability(profile, proposal):
    """Return a tentative scope recommendation from explicitly recorded profile facts."""
    facts = {field: value for field, value in profile.items()
             if field in {"entity", "product", "classification", "role", "business_model"} and value}
    actor = _fold(proposal.get("actor") or "")
    quote = _fold(proposal.get("quote") or "")
    scope_terms = [re.escape(_fold(str(facts[key]))) for key in ("role", "entity") if facts.get(key)]
    explicit_exclusion = any(re.search(
        rf"\b(?:does not apply to|shall not apply to|are excluded from)\s+{term}(?!\w)", quote
    ) for term in scope_terms)
    if profile.get("conflict") or any(not facts.get(field) for field in ("entity", "product", "role")):
        state, rationale = "Needs review", "Resolve missing or conflicting scope facts."
    elif explicit_exclusion:
        state, rationale = "Not applicable", "The source explicitly excludes a matching scope fact. Compliance must confirm."
    elif not actor or not any(
        re.search(rf"(?<!\w){re.escape(_fold(str(facts[field])))}(?!\w)", actor)
        for field in ("entity", "role")
    ):
        state, rationale = "Needs review", "The actor does not explicitly match the entity or participant role."
    elif proposal.get("exception"):
        state, rationale = "Needs review", "Review the exception before proposing scope coverage."
    elif proposal.get("condition"):
        state, rationale = "Conditionally applicable", "A scope fact matches. Confirm the source condition."
    else:
        state, rationale = "Applicable", "A scope fact explicitly matches the quoted text. Compliance review is required."
    return {"state": state, "rationale": rationale, "facts": facts, "quote": proposal.get("quote")}


def validate_gap(classification, citation, baseline_excerpt, rationale, *, excluded=False):
    if classification not in GAP_CLASSIFICATIONS:
        raise ValueError("Select a supported gap classification.")
    if not citation.strip() or not rationale.strip():
        raise ValueError("A source citation and mapping rationale are required.")
    if classification in ("Covered in baseline", "Partially covered", "Conflicts with baseline") and not baseline_excerpt.strip():
        raise ValueError("This classification requires a baseline excerpt.")
    if classification == "Not applicable" and not excluded:
        raise ValueError("Compliance must approve the exclusion first.")


def evidence_state(evidence):
    if any(item.get("decision") == "Accepted" for item in evidence):
        return "Verified"
    if any(item.get("decision") in (None, "", "Pending") for item in evidence):
        return "Evidence under review"
    return "Unverified"
