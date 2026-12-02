"""Deterministic credential-leak checks with value-free findings."""

from dataclasses import dataclass
from pathlib import Path
import re


class LeakScanError(ValueError):
    """A selected surface contains a credential or credential-like value."""

    code = "LEAK_DETECTED"

    def __init__(self, findings):
        self.findings = tuple(findings)
        super().__init__(self.code)


@dataclass(frozen=True)
class LeakFinding:
    path: str
    category: str
    line: int

    def as_dict(self):
        return {"path": self.path, "category": self.category, "line": self.line}


PATTERNS = (
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer-token", re.compile(r"\bBearer\s+[A-Za-z0-9_=-]{20,}\.[A-Za-z0-9_=-]{10,}(?:\.[A-Za-z0-9_=-]{10,})?")),
    ("credential-url", re.compile(r"\b(?:postgres(?:ql)?|mysql|redis)://[^\s:@/]+:[^\s@/]+@")),
    ("credential-assignment", re.compile(
        r"(?i)(?:password|passwd|api[_-]?token|client[_-]?secret|secret[_-]?key|private[_-]?key)"
        r"\s*(?:=|:)\s*[\"']([^\"']{8,})[\"']"
    )),
)


def _category(path):
    parts = {part.lower() for part in Path(path).parts}
    name = Path(path).name.lower()
    if "backup" in parts or "backup" in name:
        return "backup"
    if "transfer" in parts or "transfer" in name:
        return "transfer"
    if "audit" in parts or "audit" in name:
        return "audit"
    if "telemetry" in parts or "log" in parts or "logs" in parts:
        return "telemetry"
    if "artifact" in parts or "artifacts" in parts:
        return "artifact"
    if "image" in parts or "manifest" in name:
        return "image-manifest"
    return "source"


RELEASE_SURFACE_NAMES = (
    "circular_app", "deployment", "scripts", "README.md",
    "artifacts", "artifact", "logs", "telemetry", "backups", "backup",
    "transfers", "transfer", "audit-fixtures", "audit", "image-manifests",
)


def release_surfaces(root):
    """Return production/release surfaces, including optional evidence directories."""
    root = Path(root)
    return tuple(root / name for name in RELEASE_SURFACE_NAMES)


def _iter_files(paths):
    for raw_path in sorted((Path(path) for path in paths), key=lambda item: str(item)):
        if raw_path.is_symlink():
            continue
        if raw_path.is_file():
            yield raw_path
        elif raw_path.is_dir():
            yield from sorted((item for item in raw_path.rglob("*") if item.is_file() and not item.is_symlink()), key=lambda item: str(item))


def scan_paths(paths, markers=()):
    """Return stable, redacted findings for the supplied files/directories."""
    marker_values = tuple(marker for marker in markers if isinstance(marker, str) and marker)
    findings = []
    for path in _iter_files(paths):
        try:
            data = path.read_bytes()
        except OSError:
            findings.append(LeakFinding(str(path), "unreadable-surface", 0))
            continue
        if marker_values:
            binary_markers = tuple(marker.encode("utf-8") for marker in marker_values)
            if any(marker in data for marker in binary_markers):
                findings.append(LeakFinding(str(path), _category(path) + ":known-secret-marker", 0))
        if b"\x00" in data:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for line_number, line in enumerate(text.splitlines(), 1):
            category = next((name for name, pattern in PATTERNS if pattern.search(line)), None)
            if category is None and any(marker in line for marker in marker_values):
                category = "known-secret-marker"
            if category:
                findings.append(LeakFinding(str(path), _category(path) + ":" + category, line_number))
    return tuple(findings)


def assert_no_leaks(paths, markers=()):
    findings = scan_paths(paths, markers)
    if findings:
        raise LeakScanError(findings)
    return {"files": sum(1 for _ in _iter_files(paths)), "findings": 0}
