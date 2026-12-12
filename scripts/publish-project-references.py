#!/usr/bin/env python3
# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# AI attribution: Generated with AI assistance.
# Summary: Publishes exact project reference projections without moving maintained sources.

"""Regenerate this repository's conventional reference publication from its source."""

from __future__ import annotations

import argparse
from pathlib import Path


def publish(root: Path, *, check: bool = False) -> bool:
    """Copy root terminology.md into its reference root, or check exact freshness.

    Return False for an absent or stale projection in check mode. Raise OSError for
    unreadable sources and ValueError for a publication path redirected by symlinks.
    Ordinary publication creates the conventional directory and writes source bytes.
    """
    root = root.resolve()
    source = root / "terminology.md"
    destination = root / ".agents" / "reference" / "terminology.md"
    for path in (destination.parent.parent, destination.parent, destination):
        if path.is_symlink():
            raise ValueError("Project reference publication paths must not be symlinks.")
    content = source.read_bytes()
    fresh = destination.is_file() and destination.read_bytes() == content
    if check or fresh:
        return fresh
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    return True


def main() -> int:
    """Publish this checkout's references; --check fails on absent or stale output."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check freshness without writing.")
    args = parser.parse_args()
    if not publish(Path(__file__).resolve().parents[1], check=args.check):
        print("Project reference projection is stale; run scripts/publish-project-references.py.")
        return 1
    print("Project reference projection matches terminology.md.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
