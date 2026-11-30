"""Read-only original and extracted evidence views."""
from html import escape
import re

from .pdf import pdf_page_sections
from .evidence import annexure_references


HTML_REVIEW_LIMIT = 60000
HTML_ANCHOR_LIMIT = 100
HTML_LOCATOR = re.compile(
    r"^\s*(?:"
    r"(?:(?:clause|section|table|annex(?:ure)?|appendix)\s+[A-Z0-9][A-Z0-9.()/-]*)(?:\s|[.:—-]|$)"
    r"|(?:\d+(?:\.\d+)+)[.)]?\s"
    r")", re.IGNORECASE,
)


def source_view(source):
    source_id = int(source["id"])
    download = f"/sources/{source_id}/original"
    excerpt = source["body_text"]
    is_pdf = source["content_type"] == "application/pdf"
    if is_pdf:
        preview = f"/sources/{source_id}/preview"
        original = (
            f'<p><a href="{preview}">Open original PDF</a> · '
            f'<a href="{download}">Download original PDF</a></p>'
            f'<iframe title="Original PDF" name="original-pdf" sandbox src="{preview}#page=1" '
            'style="display:block;width:100%;min-height:32rem;border:1px solid #ced6e2"></iframe>'
        )
        extracted = pdf_view(excerpt, preview)
    else:
        original = (
            f'<p><a href="{download}">Download original publication</a></p>'
            '<p class="muted">The downloaded file retains the publisher’s original markup. '
            'Use the text pane for in-app inspection.</p>'
        )
        extracted = html_view(excerpt)
    status = source["parse_status"]
    references = annexure_references(excerpt)
    reference_view = annexure_view(references, download, is_pdf)
    warning = ""
    if not status.startswith("Text available"):
        warning = (
            f'<p class="muted" role="status">Source extraction status: {escape(status)}. '
            'Review missing text or material against the original before approval.</p>'
        )
    return (
        f'{warning}{reference_view}<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,23rem),1fr));'
        'gap:1.25rem"><div style="min-width:0"><h3>Original publication</h3>'
        f'{original}</div><div style="min-width:0"><h3>Extracted text</h3>{extracted}</div></div>'
    )


def annexure_view(references, original, is_pdf):
    if not references:
        return ""
    rows = []
    for reference in references:
        locators = reference.get("heading_locators", [])
        if reference["heading_locator"]:
            locator = reference["heading_locator"]
        elif locators:
            locator = "Ambiguous extracted headings: " + ", ".join(locators)
        else:
            locator = "No matching extracted heading"
        page_link = ""
        if is_pdf and reference["heading_locator"]:
            match = re.search(r"Page (\d+)", reference["heading_locator"])
            if match:
                page_link = f' · <a href="{original.replace("/original", "/preview")}#page={match[1]}">Open original page {match[1]}</a>'
        rows.append(
            "<li><strong>" + escape(reference["reference"]) + "</strong>: "
            + escape(reference["status"]) + " (" + escape(reference["locator"]) + ")"
            + ("; matching heading at " + escape(locator) if reference["heading_locator"] else
               ("; " + escape(locator) if locators else ""))
            + page_link + "<blockquote><pre>" + escape(reference["quote"]) + "</pre></blockquote></li>"
        )
    return ('<section aria-labelledby="annexure-references"><h3 id="annexure-references">Annexure references</h3>'
            '<p>These deterministic checks show headings found in extracted text. A heading not located here '
            'does not establish that the annexure is absent from the original.</p><ul>'
            + "".join(rows) + "</ul></section>")


def pdf_view(excerpt, preview):
    pages = list(pdf_page_sections(excerpt))
    if not pages:
        return html_view(excerpt)
    links = " ".join(f'<a href="#page-{number}">Page {number}</a>' for number, _, _ in pages)
    articles = []
    for number, label, body in pages:
        if label == "No readable text":
            evidence = '<p>Check the original page before relying on this extraction.</p>'
        else:
            evidence = f'<pre>{escape(body)}</pre>'
        articles.append(
            f'<article id="page-{number}"><h4>Page {number}</h4><p>{escape(label)}. '
            f'<a target="original-pdf" href="{preview}#page={number}">Show original page {number}</a> · '
            f'<a href="{preview}#page={number}">Open original page {number}</a></p>{evidence}</article>'
        )
    return f'<nav aria-label="Extracted pages">{links}</nav>{"".join(articles)}'


def html_view(excerpt):
    if not excerpt:
        return '<p class="muted">No extracted text is available.</p>'
    loaded = excerpt[:HTML_REVIEW_LIMIT]
    anchors = []
    lines = []
    for line in loaded.splitlines():
        if len(anchors) < HTML_ANCHOR_LIMIT and HTML_LOCATOR.match(line):
            number = len(anchors) + 1
            anchors.append(f'<li><a href="#section-{number}">{escape(line.strip()[:100])}</a></li>')
            lines.append(f'<span id="section-{number}">{escape(line)}</span>')
        else:
            lines.append(escape(line))
    contents = "\n".join(lines)
    navigation = ('<details><summary>Find a clause, section or table</summary>'
                  f'<ul>{"".join(anchors)}</ul></details>' if anchors else "")
    cutoff = ('<p class="muted">Showing the first 60,000 characters. '
              'Download the original for the complete publication.</p>'
              if len(excerpt) > HTML_REVIEW_LIMIT else "")
    return f'{navigation}<pre>{contents}</pre>{cutoff}'
