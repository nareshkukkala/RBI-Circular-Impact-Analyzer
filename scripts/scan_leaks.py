#!/usr/bin/env python3
"""Scan selected release/runtime surfaces without echoing sensitive content."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from circular_app.leak_scan import LeakScanError, assert_no_leaks, release_surfaces


def main(argv=None):
    parser = argparse.ArgumentParser(description="Scan release surfaces for credential leakage.")
    parser.add_argument("paths", nargs="*", type=Path, help="files or directories to scan")
    parser.add_argument("--marker", action="append", default=[], help="synthetic marker to scan for")
    args = parser.parse_args(argv)
    try:
        result = assert_no_leaks(args.paths or release_surfaces(ROOT), args.marker)
    except LeakScanError as exc:
        safe = ",".join(f"{finding.category}@{finding.path}:{finding.line}" for finding in exc.findings)
        print(f"LEAK_SCAN_FAILED code={exc.code} findings={safe}", file=sys.stderr)
        return 2
    print(f"LEAK_SCAN_OK files={result['files']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
