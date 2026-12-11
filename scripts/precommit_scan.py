#!/usr/bin/env python3
"""Refuse commits that carry secrets or private identity files.

Two checks, both reporting ``path:line: rule`` and never the matched text:

  * path rules: identity and memory files (SOUL/USER/MEMORY, raw proposals and
    critic logs, memories/, .env, state.db, backups, bytecode) must not be
    committed to this repo
  * content rules: added lines are scanned for key and token shapes, hex
    wallet addresses, private-key blocks and recovery-phrase wording

A line containing ``scan:allow`` is skipped (for test fixtures).

Usage:
    precommit_scan.py --staged                 # used by the pre-commit hook
    precommit_scan.py --range origin/master..HEAD   # check before pushing

Exit codes: 0 clean, 1 findings, 2 bad input / git failure.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys

PATH_RULES = [
    ("memories-dir", re.compile(r"(^|/)memories/")),
    ("identity-file", re.compile(r"(^|/)(SOUL|USER|MEMORY)\.md$")),
    ("raw-proposals-or-critic-log", re.compile(r"(^|/)(personality|autonomy)-(proposals|critic-log)\.md$")),
    ("env-file", re.compile(r"(^|/)\.env")),
    ("backup-file", re.compile(r"\.bak($|\.)")),
    ("bytecode", re.compile(r"(\.pyc$|(^|/)__pycache__/)")),
    ("state-db", re.compile(r"(^|/)state\.db")),
    ("secret-material", re.compile(r"(\.seed|\.enc$|(^|/)auth\.json$|\.pem$|\.key$)")),
]

CONTENT_RULES = [
    ("api-key-sk", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("telegram-bot-token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b")),
    ("hex-address-40", re.compile(r"\b0x[a-fA-F0-9]{40}\b")),
    ("hex-key-64", re.compile(r"\b0x[a-fA-F0-9]{64}\b")),
    ("private-key-block", re.compile("PRIVATE" + r" KEY")),
    ("seed-phrase", re.compile(r"\b(seed[ _-]?phrase|mnemonic|seed words)\b", re.IGNORECASE)),  # scan:allow
]

ALLOW_MARKER = "scan:allow"


def run_git(*args: str) -> str:
    result = subprocess.run(["git", *args], capture_output=True, text=True, errors="replace")
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip()[:200])
    return result.stdout


def check_path(path: str) -> list[str]:
    return [f"{path}: path rule '{name}'" for name, rx in PATH_RULES if rx.search(path)]


def check_added_lines(diff_text: str) -> list[str]:
    findings: list[str] = []
    path = None
    lineno = 0
    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            path = raw[6:] if raw.startswith("+++ b/") else None
            continue
        hunk = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", raw)
        if hunk:
            lineno = int(hunk.group(1))
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            text = raw[1:]
            if path and ALLOW_MARKER not in text:
                for name, rx in CONTENT_RULES:
                    if rx.search(text):
                        findings.append(f"{path}:{lineno}: content rule '{name}'")
            lineno += 1
    return findings


def scan(diff_args: list[str]) -> list[str]:
    names = run_git("diff", *diff_args, "--name-only", "--diff-filter=ACMR").splitlines()
    findings: list[str] = []
    for name in names:
        findings.extend(check_path(name))
    findings.extend(check_added_lines(run_git("diff", *diff_args, "-U0", "--no-color", "--diff-filter=ACMR")))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--staged", action="store_true")
    group.add_argument("--range", dest="rev_range")
    args = parser.parse_args(argv)
    try:
        findings = scan(["--cached"] if args.staged else [args.rev_range])
    except RuntimeError as exc:
        print(f"precommit_scan: git failed: {exc}", file=sys.stderr)
        return 2
    if findings:
        print("precommit_scan: BLOCKED (matched text is not printed)", file=sys.stderr)
        for finding in findings:
            print("  " + finding, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
