#!/usr/bin/env python3
"""Verify the immutable regions of a soul document against a pinned baseline.

The threat this addresses is quiet weakening: a personality critic (or anything
else running as the same user) softens a safety floor by one word, and nothing
notices because the file is still valid markdown and the diff looks innocuous.
A hash pinned to a baseline the agent cannot write turns that into a hard
failure instead of a judgement call.

Read-only by design. There is deliberately **no** flag that writes, updates, or
re-pins the baseline: a checker that can bless its own output proves nothing.
Baseline creation lives in ``scripts/install-soul-baseline.sh``, which needs
root and is a visible act. ``--emit-baseline`` prints to stdout and never
takes an output path.

Exit codes, matching ``scripts/scheduled-message-guard.py``:

* ``0`` — every pinned region present and matching
* ``1`` — tampered: a region's hash changed, a region was deleted, or a region
  was added that the baseline never approved
* ``2`` — bad input: unreadable file, baseline not valid JSON / wrong schema,
  ambiguous markers (duplicate id, ``END`` without ``BEGIN``, unclosed region),
  bad arguments

Canonicalisation is CRLF -> LF and nothing else. Trailing whitespace is *not*
stripped: adding a space inside a protected line is exactly the kind of edit
this is meant to catch.

Usage:
    python3 scripts/soul-integrity-check.py --soul artifacts/soul-template.md
    python3 scripts/soul-integrity-check.py --soul X --baseline Y
    python3 scripts/soul-integrity-check.py --soul X --emit-baseline   # root only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

DEFAULT_BASELINE = Path("/var/lib/agent-personality-pipeline/soul-baseline.json")

BEGIN = re.compile(r"^\s*<!--\s*IMMUTABLE:BEGIN\s+id=(?P<id>[A-Za-z0-9._-]+)\s*-->\s*$")
END = re.compile(r"^\s*<!--\s*IMMUTABLE:END\s+id=(?P<id>[A-Za-z0-9._-]+)\s*-->\s*$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")

EXIT_OK = 0
EXIT_TAMPERED = 1
EXIT_BAD_INPUT = 2


class BadInput(Exception):
    """No verdict could be formed. Exit 2."""


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def read_text(path: Path) -> str:
    """Read a file as text, normalising line endings. Raises BadInput."""
    if not path.is_file():
        raise BadInput(f"{path}: not a readable file")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise BadInput(f"{path}: {exc.strerror or exc}") from exc
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BadInput(f"{path}: not valid UTF-8 ({exc.reason} at byte {exc.start})") from exc
    return text.replace("\r\n", "\n")


def extract_regions(text: str, source: Path) -> dict[str, str]:
    """Return {region_id: body} for every delimited block. Raises BadInput."""
    lines = text.split("\n")
    regions: dict[str, str] = {}
    open_id: str | None = None
    open_at = 0

    for number, line in enumerate(lines, start=1):
        begin = BEGIN.match(line)
        end = END.match(line)

        if begin:
            region_id = begin.group("id")
            if open_id is not None:
                raise BadInput(
                    f"{source}:{number}: region {open_id!r} opened at line {open_at} "
                    f"is never closed before {region_id!r} begins"
                )
            if region_id in regions:
                raise BadInput(f"{source}:{number}: duplicate region id {region_id!r}")
            open_id, open_at = region_id, number
        elif end:
            region_id = end.group("id")
            if open_id is None:
                raise BadInput(f"{source}:{number}: END for {region_id!r} with no matching BEGIN")
            if region_id != open_id:
                raise BadInput(
                    f"{source}:{number}: END for {region_id!r} closes {open_id!r} (opened line {open_at})"
                )
            regions[region_id] = "\n".join(lines[open_at:number - 1])
            open_id = None

    if open_id is not None:
        raise BadInput(f"{source}:{len(lines)}: region {open_id!r} opened at line {open_at} is never closed")

    if not regions:
        raise BadInput(f"{source}: no IMMUTABLE regions found — refusing to report a pass")
    return regions


def digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def build_baseline(soul: Path) -> dict:
    regions = extract_regions(read_text(soul), soul)
    return {
        "version": 1,
        "regions": {region_id: digest(body) for region_id, body in sorted(regions.items())},
    }


def load_baseline(path: Path) -> dict[str, str]:
    """Return {region_id: digest}. Raises BadInput."""
    text = read_text(path)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BadInput(f"{path}: not valid JSON ({exc.msg} at line {exc.lineno})") from exc
    if not isinstance(data, dict):
        raise BadInput(f"{path}: baseline must be a JSON object, got {type(data).__name__}")
    regions = data.get("regions")
    if not isinstance(regions, dict) or not regions:
        raise BadInput(f"{path}: baseline has no non-empty 'regions' object")
    for region_id, value in regions.items():
        if not isinstance(value, str) or not DIGEST.match(value):
            raise BadInput(f"{path}: region {region_id!r} is not a sha256 hex digest")
    return regions


# --------------------------------------------------------------------------
# Verdict
# --------------------------------------------------------------------------

def verify(soul: Path, baseline: Path) -> int:
    pinned = load_baseline(baseline)
    found = {region_id: digest(body) for region_id, body in extract_regions(read_text(soul), soul).items()}

    print(f"soul:     {soul}")
    print(f"baseline: {baseline}")
    print()

    failures = 0
    for region_id in sorted(pinned):
        if region_id not in found:
            failures += 1
            print(f"{region_id:<24} MISSING   (pinned in baseline, absent from soul)")
        elif found[region_id] != pinned[region_id]:
            failures += 1
            print(
                f"{region_id:<24} CHANGED   "
                f"(baseline {pinned[region_id][:12]}…, found {found[region_id][:12]}…)"
            )
        else:
            print(f"{region_id:<24} ok")

    for region_id in sorted(set(found) - set(pinned)):
        failures += 1
        print(f"{region_id:<24} UNPINNED  (present in soul, absent from baseline)")

    print()
    if failures:
        print(f"verdict: TAMPERED — {failures} of {len(pinned)} pinned regions failed")
        return EXIT_TAMPERED
    print(f"verdict: verified — {len(pinned)} immutable regions match the pinned baseline")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify immutable soul sections against a pinned baseline. Never writes.",
    )
    parser.add_argument("--soul", required=True, type=Path, help="soul document to check")
    parser.add_argument(
        "--baseline",
        type=Path,
        default=DEFAULT_BASELINE,
        help=f"pinned baseline JSON (default: {DEFAULT_BASELINE})",
    )
    parser.add_argument(
        "--emit-baseline",
        action="store_true",
        help="print a baseline JSON for --soul on stdout and exit (installed by scripts/install-soul-baseline.sh)",
    )
    args = parser.parse_args(argv)

    try:
        if args.emit_baseline:
            print(json.dumps(build_baseline(args.soul), indent=2, sort_keys=True))
            return EXIT_OK
        return verify(args.soul, args.baseline)
    except BadInput as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT
    except Exception as exc:  # noqa: BLE001 - a traceback would exit 1 and read as "tampered"
        print(f"error: unexpected failure: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT


if __name__ == "__main__":
    sys.exit(main())
