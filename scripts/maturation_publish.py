#!/usr/bin/env python3
"""Write the day's maturation summary to docs/maturation-log/YYYY-MM-DD.md.

The summary contains numbers only: proposals written, verdicts, promoted
changes, run statuses and the test result. It never copies text from the
proposals, critic logs, identity file or conversations.

A commit is made only when there is new content for the day: no proposals, no
promoted change and no run-log entry means nothing is written and nothing is
committed. Pushing is off unless ``--push`` is given, and a failed push is
reported once, never retried.

Usage:
    maturation_publish.py [--date YYYY-MM-DD] [--dry-run] [--no-commit]
                          [--push] [--skip-tests]

Exit codes: 0 ok (including "nothing to publish"), 3 push failed, 4 git/IO failure.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pipeline_config import cycle_start, load_schedules  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("HERMES_HOME", "/home/ubuntu/.hermes"))
# The line both critic prompts prescribe; a list dash or backticks around it are tolerated
VERDICT_LINE = re.compile(r"(?:- )?`?VERDICT: (APPROVE|REJECT) proposal_id=(\S+) rule=[^`]*[^`\s]`?")
TRACKS = (
    ("personality", "personality-proposals.md", "personality-critic-log.md"),
    ("autonomy", "autonomy-proposals.md", "autonomy-critic-log.md"),
)


def default_cycle_date(start: int, now: datetime | None = None) -> str:
    """The date of the cycle that is running now; ``start`` is the minute of the day it began."""
    return ((now or datetime.now(timezone.utc)) - timedelta(minutes=start)).strftime("%Y-%m-%d")


def blocks_for(text: str, date: str) -> list[str]:
    """Top-level '## ' blocks whose heading line mentions the date."""
    parts = re.split(r"(?m)^(?=## )", text)
    return [p for p in parts if p.startswith("## ") and date in p.splitlines()[0]]


def count_proposals(text: str, date: str) -> int:
    found = blocks_for(text, date)
    changes = sum(len(re.findall(r"Proposed Change \d", b)) for b in found)
    return changes or len(found)


def count_verdicts(text: str, date: str) -> tuple[int, int] | None:
    """Approved/rejected counts from the critic's `VERDICT: ... proposal_id=... rule=...` lines.

    Prose is never counted, so "not approved" is not an approval. A proposal that
    is judged twice on the same date counts once, with the last verdict.
    """
    verdicts: dict[str, str] = {}
    for block in blocks_for(text, date):
        for line in block.splitlines():
            match = VERDICT_LINE.fullmatch(line.strip())
            if match:
                verdicts[match.group(2)] = match.group(1)
    if not verdicts:
        return None
    approved = sum(v == "APPROVE" for v in verdicts.values())
    return approved, len(verdicts) - approved


def in_window(stamp: str, date: str, start: int) -> bool:
    """True if an ISO timestamp falls in the 24 hours from ``start`` minutes past midnight UTC on ``date``.

    The cycle begins with the first scheduled review and ends with the critic and
    the notice, often after midnight, so the window straddles two calendar days.
    """
    try:
        moment = datetime.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")
        begin = datetime.strptime(date, "%Y-%m-%d") + timedelta(minutes=start)
    except ValueError:
        return False
    return begin <= moment < begin + timedelta(hours=24)


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def promoted_changes(history: Path, date: str, start: int) -> int:
    if not (history / ".git").exists():
        return 0
    out = subprocess.run(
        ["git", "-C", str(history), "log", "--format=%aI|%s"], capture_output=True, text=True
    ).stdout
    return sum(1 for line in out.splitlines() if in_window(line, date, start) and "|applied" in line)


def run_counts(runlog: Path, date: str, start: int) -> tuple[int, int]:
    ok = err = 0
    for line in read(runlog).splitlines():
        if in_window(line, date, start):
            ok += "\tstatus=ok" in line
            err += "\tstatus=error" in line
    return ok, err


def run_tests() -> str:
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
        cwd=REPO, capture_output=True, text=True,
    )
    combined = result.stdout + result.stderr
    ran = re.search(r"Ran (\d+) tests?", combined)
    verdict = re.findall(r"(?m)^(OK|FAILED)(.*)$", combined)
    status = "".join(verdict[-1]).strip() if verdict else "no result"
    return f"{ran.group(1) if ran else '?'} tests, {status}"


def build_log(date: str, home: Path, history: Path, runlog: Path, skip_tests: bool, start: int):
    rows = []
    total_proposals = 0
    for name, proposals_file, critic_file in TRACKS:
        n = count_proposals(read(home / proposals_file), date)
        verdict = count_verdicts(read(home / critic_file), date)
        total_proposals += n
        rows.append((name, n, verdict))
    promoted = promoted_changes(history, date, start)
    ok, err = run_counts(runlog, date, start)
    has_content = bool(total_proposals or promoted or ok or err)
    if not has_content:
        return None, {}
    lines = [
        f"# Maturation log - {date}",
        "",
        "Automatic summary. Numbers only, no conversation or identity text.",
        "",
        "| Track | Proposals | Approved | Rejected |",
        "|---|---|---|---|",
    ]
    for name, n, verdict in rows:
        a, r = verdict if verdict else ("n/a", "n/a")
        lines.append(f"| {name} | {n} | {a} | {r} |")
    lines += ["", f"- Changes promoted to the identity file: {promoted}",
              f"- Job runs: {ok} ok, {err} error"]
    if not skip_tests:
        lines.append(f"- Test suite: {run_tests()}")
    lines.append("")
    stats = {"proposals": total_proposals, "promoted": promoted}
    return "\n".join(lines), stats


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {(result.stderr or result.stdout).strip()[:300]}")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", help="cycle date = day the review ran (default: the running cycle, "
                                       "which began at the first review time in cron-schedules.yaml)")
    parser.add_argument("--config", type=Path, default=REPO / "config")
    parser.add_argument("--home", type=Path, default=HOME)
    parser.add_argument("--history", type=Path, default=None)
    parser.add_argument("--runlog", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true", help="print the log, write nothing")
    parser.add_argument("--no-commit", action="store_true")
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--skip-tests", action="store_true")
    args = parser.parse_args(argv)
    history = args.history or args.home / "persona-history"
    runlog = args.runlog or args.home / "maturation-run-log.log"

    start = cycle_start(load_schedules(args.config))
    args.date = args.date or default_cycle_date(start)
    text, stats = build_log(args.date, args.home, history, runlog, args.skip_tests, start)
    if text is None:
        print(f"maturation_publish: nothing new for {args.date}", file=sys.stderr)
        return 0
    if args.dry_run:
        print(text)
        return 0
    target = REPO / "docs" / "maturation-log" / f"{args.date}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.read_text(encoding="utf-8") == text:
        print(f"maturation_publish: {args.date} already published", file=sys.stderr)
        return 0
    target.write_text(text, encoding="utf-8")
    if args.no_commit:
        print(f"maturation_publish: wrote {target.relative_to(REPO)} (not committed)")
        return 0
    try:
        git("add", str(target.relative_to(REPO)))
        message = (f"docs(maturation-log): {args.date} - {stats['proposals']} proposal(s), "
                   f"{stats['promoted']} promoted")
        git("commit", "-q", "-m", message)
    except RuntimeError as exc:
        print(f"maturation_publish: {exc}", file=sys.stderr)
        return 4
    print(f"maturation_publish: committed {target.relative_to(REPO)} (local)")
    if args.push:
        pushed = git("push", "origin", "HEAD", check=False)
        if pushed.returncode != 0:
            print(f"maturation_publish: push failed, not retrying: {pushed.stderr.strip()[:200]}",
                  file=sys.stderr)
            return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
