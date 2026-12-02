"""Extract PDF evidence with bounded local tools."""
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from .sources import MAX_BYTES

PAGE_LIMIT = 30
PAGE_CHARS = 20_000
MAX_RESULT_CHARS = PAGE_LIMIT * PAGE_CHARS
PDF_TIMEOUT = 120
PAGE_HEADING = re.compile(
    r"(?m)^Page ([1-9][0-9]*) — "
    r"(OCR \(verify against original\)|Extracted text|No readable text|Text truncated)[ \t]*$"
)


def run_ocr(command, raw=b"", timeout=PDF_TIMEOUT):
    result = subprocess.run(
        command, input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=timeout, check=True,
    )
    if isinstance(result.stdout, (bytes, bytearray)) and len(result.stdout) > MAX_BYTES:
        raise ValueError("The PDF worker response exceeds the direct size limit.")
    return result


def parse_worker_result(stdout):
    if not isinstance(stdout, (str, bytes, bytearray)):
        raise ValueError("The PDF worker returned malformed evidence.")
    if isinstance(stdout, (bytes, bytearray)) and len(stdout) > MAX_BYTES:
        raise ValueError("The PDF worker response exceeds the direct size limit.")
    if isinstance(stdout, str) and len(stdout.encode("utf-8")) > MAX_BYTES:
        raise ValueError("The PDF worker response exceeds the direct size limit.")
    try:
        result = json.loads(stdout)
        pages = result["pages"]
        total = result["totalPages"]
        ocr_pages = result["ocrPages"]
        truncated = result.get("truncatedPages", [])
        if (type(total) is not int or total < 1 or not isinstance(pages, list)
                or not 0 < len(pages) <= min(total, PAGE_LIMIT)
                or any(not isinstance(page, str) or len(page) > PAGE_CHARS for page in pages)
                or not all(isinstance(group, list) and all(
                    type(index) is int and 1 <= index <= len(pages) for index in group
                ) for group in (ocr_pages, truncated))):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("The PDF worker returned an invalid extraction result.") from exc
    return result


def render_with_poppler(renderer, command, raw, result, deadline, tesseract=None):
    with TemporaryDirectory(prefix="rbi-pdf-") as directory:
        source = Path(directory) / "original.pdf"
        source.write_bytes(raw)
        rendered = []
        for index, text in enumerate(result["pages"], 1):
            if text.strip():
                continue
            prefix = Path(directory) / f"page-{index}"
            remaining = deadline - monotonic()
            if remaining <= 1:
                break
            try:
                subprocess.run(
                    [renderer, "-f", str(index), "-l", str(index), "-scale-to", "1750",
                     "-singlefile", "-png", str(source), str(prefix)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    check=True, timeout=min(10, remaining),
                )
            except (OSError, subprocess.SubprocessError):
                continue
            image = prefix.with_suffix(".png")
            if image.is_file():
                rendered.append((index, image))
        remaining = deadline - monotonic()
        if rendered and command and remaining > 1:
            try:
                fallback = parse_worker_result(run_ocr(
                    [*command, *(str(image) for _, image in rendered)],
                    timeout=remaining,
                ).stdout)
            except (OSError, ValueError, subprocess.SubprocessError):
                fallback = {"pages": []}
            for offset, ((index, _), text) in enumerate(zip(rendered, fallback["pages"]), 1):
                if text.strip():
                    result["pages"][index - 1] = text
                    result["ocrPages"].append(index)
                    if offset in fallback.get("truncatedPages", []):
                        result.setdefault("truncatedPages", []).append(index)
        if tesseract:
            for index, image in rendered:
                if result["pages"][index - 1].strip():
                    continue
                remaining = deadline - monotonic()
                if remaining <= 1:
                    break
                try:
                    text = run_ocr([tesseract, str(image), "stdout", "-l", "eng"],
                                   timeout=min(20, remaining)).stdout.decode("utf-8").strip()
                except (OSError, UnicodeError, subprocess.SubprocessError):
                    continue
                if text:
                    result["pages"][index - 1] = text[:PAGE_CHARS]
                    result["ocrPages"].append(index)
                    if len(text) > PAGE_CHARS:
                        result.setdefault("truncatedPages", []).append(index)
    return result


def poppler_text(raw, deadline):
    pdfinfo, pdftotext = shutil.which("pdfinfo"), shutil.which("pdftotext")
    if not pdfinfo or not pdftotext:
        raise ValueError("Install Poppler to extract embedded PDF text on this platform.")
    try:
        info = run_ocr([pdfinfo, "-"], raw, timeout=min(15, deadline - monotonic())).stdout
        count = re.search(rb"(?m)^Pages:\s+([0-9]+)", info)
        if not count or int(count[1]) < 1:
            raise ValueError("The PDF did not report any readable pages.")
        total = int(count[1])
        text = run_ocr(
            [pdftotext, "-f", "1", "-l", str(min(total, PAGE_LIMIT)), "-enc", "UTF-8", "-", "-"],
            raw, timeout=deadline - monotonic(),
        ).stdout.decode("utf-8")
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        raise ValueError("The PDF could not be read by Poppler. Check that it is unlocked.") from exc
    pages = text.split("\f")[:min(total, PAGE_LIMIT)]
    pages.extend([""] * (min(total, PAGE_LIMIT) - len(pages)))
    return {
        "pages": [page[:PAGE_CHARS] for page in pages],
        "totalPages": total, "ocrPages": [],
        "truncatedPages": [i for i, page in enumerate(pages, 1) if len(page) > PAGE_CHARS],
    }


def read_pdf(raw):
    if not isinstance(raw, bytes) or isinstance(raw, bytearray) or not raw:
        raise ValueError("The PDF payload is malformed.")
    if len(raw) > MAX_BYTES:
        raise ValueError("The PDF payload exceeds 8 MiB.")
    if not raw.startswith(b"%PDF-"):
        raise ValueError("The PDF payload is malformed.")
    deadline = monotonic() + PDF_TIMEOUT
    swift = shutil.which("swift") if platform.system() == "Darwin" else None
    command = [swift, str(Path(__file__).with_name("pdf_worker.swift"))] if swift else None
    try:
        if command:
            result = parse_worker_result(run_ocr(command, raw, timeout=deadline - monotonic()).stdout)
        else:
            result = poppler_text(raw, deadline)
        if any(not text.strip() for text in result["pages"]):
            renderer = shutil.which("pdftoppm")
            tesseract = shutil.which("tesseract")
            if renderer and (command or tesseract):
                result = render_with_poppler(renderer, command, raw, result, deadline, tesseract)
            if not any(text.strip() for text in result["pages"]) and not (renderer and tesseract):
                raise ValueError(
                    "The PDF has no readable embedded text. Install Poppler and Tesseract "
                    "(brew install poppler tesseract on macOS) and retry OCR."
                )
        return result
    except subprocess.TimeoutExpired as exc:
        raise ValueError("PDF extraction timed out. Try again or use a smaller PDF.") from exc
    except OSError as exc:
        raise ValueError("The PDF extraction worker could not start.") from exc
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 2:
            raise ValueError("The PDF could not be opened. Check that it is readable and unlocked.") from exc
        raise ValueError("The macOS PDF extraction worker failed. Check that the Apple command line tools are installed.") from exc


def format_pdf_pages(result):
    pages = result["pages"]
    ocr = set(result["ocrPages"])
    truncated = set(result.get("truncatedPages", []))
    total = result["totalPages"]
    readable = sum(bool(page.strip()) for page in pages)
    if not readable:
        return "", f"No readable text · 0/{total} pages"
    blocks = []
    for index, page in enumerate(pages, 1):
        if page.strip():
            label = "OCR (verify against original)" if index in ocr else "Extracted text"
            if index in truncated:
                label = "Text truncated"
            # Indent literal marker lines in source text so they cannot become UI anchors.
            page = PAGE_HEADING.sub(lambda heading: " " + heading[0], page.strip())
            blocks.append(f"Page {index} — {label}\n{page}")
        else:
            blocks.append(f"Page {index} — No readable text")
    label = "Partial extraction" if readable < total or truncated else "Text available"
    status = f"{label} · {readable}/{total} pages · {len(ocr)} OCR"
    if truncated:
        status += f" · {len(truncated)} truncated"
    return "\n\n".join(blocks), status


def pdf_page_sections(text):
    """Yield (page number, evidence label, excerpt) for stored page markers."""
    headings = list(PAGE_HEADING.finditer(text))
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        yield int(heading[1]), heading[2], text[heading.end():end].strip()


def first_page_metadata(text):
    lines = [line.strip() for line in text.splitlines()[:35]]
    text = "\n".join(lines)
    reference = re.search(
        r"(?im)^[ \t]*(?:Circular(?:\s+Reference|\s+No\.?)\s*:\s*)?"
        r"((?:NPCI/UPI/|RBI/)[A-Z0-9][A-Z0-9 ./-]{4,75})[ \t]*$",
        text,
    )
    month = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    day = r"(?:[1-9]|[12][0-9]|3[01])(?:st|nd|rd|th)?"
    date = re.search(
        rf"(?im)^[ \t]*(?:Date(?: of (?:issue|publication))?[ \t]*:[ \t]*)?"
        rf"({day}[ \t]+{month}[ \t]+\d{{4}}|{month}[ \t]+{day},?[ \t]+\d{{4}})[ \t]*$",
        text,
    )
    subject = re.search(r"(?im)^[ \t]*(?:Subject|Sub)[ \t]*:[ \t]*([^\n]+)", text)
    return (subject[1].strip() if subject else None,
            reference[1].strip() if reference else None,
            date[1].strip() if date else None)
