#!/usr/bin/env python3
"""Snapshot, notify and run-log helpers for the daily maturation pipeline.

Only the critic job writes the identity file. This tool never edits it, with
one exception: ``rollback``, which is an explicit act by the owner (or by the
agent when the owner asks for it). Everything else only reads the identity file
and writes to a local git history and a run log.

Subcommands:
  pre       snapshot the current identity file into the history repo, so the
            state *before* the critic edits it is always recoverable
  post      if the identity file differs from the last snapshot: commit it and
            print a chat-ready diff summary (plus an alert when a security
            section changed). Prints nothing when unchanged, so a no-agent
            cron job stays silent.
  runlog    append one line (time, job, status, proposals, judged) to the run log
  rollback  restore the identity file from a snapshot (default: the one before
            the latest) and record the restore as a new snapshot

The history repo is local only. It never gets a remote.

Usage:
    persona_tools.py pre
    persona_tools.py post [--dry-run]
    persona_tools.py runlog --job personality-critic --status ok --proposals 1 --judged 1
    persona_tools.py rollback [--to REV]
    persona_tools.py --soul X --history DIR --runlog FILE <subcommand>   # overrides
"""

from __future__ import annotations

import argparse
import difflib
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from identity_lock import identity_lock  # noqa: E402

HOME = Path(os.environ.get("HERMES_HOME", "/home/ubuntu/.hermes"))
DEFAULT_SOUL = HOME / "SOUL.md"
DEFAULT_HISTORY = HOME / "persona-history"
DEFAULT_RUNLOG = HOME / "maturation-run-log.log"

# Sections that guard the owner and prompt-injection handling. A change here is
# not blocked, it is flagged loudly in the summary.
SECURITY_SECTIONS = ("Owner vs Public Users", "Instruksi yang nyelip di konten")

MAX_DIFF_LINES = 40
MAX_LINE_CHARS = 160

_IDENT = {
    "GIT_AUTHOR_NAME": "persona-history",
    "GIT_AUTHOR_EMAIL": "persona-history@localhost",
    "GIT_COMMITTER_NAME": "persona-history",
    "GIT_COMMITTER_EMAIL": "persona-history@localhost",
}


def git(history: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(_IDENT)
    result = subprocess.run(
        ["git", "-C", str(history), *args], capture_output=True, text=True, env=env
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()[:200]}")
    return result


def ensure_repo(history: Path) -> None:
    if (history / ".git").exists():
        return
    history.mkdir(parents=True, exist_ok=True)
    history.chmod(0o700)  # the history holds the identity file
    git(history, "init", "-q")
    git(history, "config", "user.name", _IDENT["GIT_AUTHOR_NAME"])
    git(history, "config", "user.email", _IDENT["GIT_AUTHOR_EMAIL"])
    git(history, "config", "commit.gpgsign", "false")


def last_snapshot(history: Path) -> str | None:
    result = git(history, "show", "HEAD:SOUL.md", check=False)
    return result.stdout if result.returncode == 0 else None


def snapshot(soul: Path, history: Path, message: str) -> str | None:
    """Copy the identity file into the history repo and commit if it changed."""
    ensure_repo(history)
    (history / "SOUL.md").write_bytes(soul.read_bytes())
    git(history, "add", "SOUL.md")
    if git(history, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return None
    git(history, "commit", "-q", "-m", message)
    return git(history, "rev-parse", "--short", "HEAD").stdout.strip()


def section(text: str, title: str) -> str | None:
    """Text of the '## <title>...' section, up to the next '## ' heading."""
    out: list[str] = []
    grab = False
    for line in text.splitlines():
        if line.startswith("## "):
            if grab:
                break
            if line[3:].strip().startswith(title):
                grab = True
        if grab:
            out.append(line)
    return "\n".join(out) if out else None


def changed_security_sections(old: str, new: str) -> list[str]:
    return [t for t in SECURITY_SECTIONS if section(old, t) != section(new, t)]


def diff_lines(old: str, new: str) -> tuple[list[str], int, int]:
    shown: list[str] = []
    added = removed = 0
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0):
        if line.startswith(("+++", "---", "@@")):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
        else:
            continue
        shown.append(line if len(line) <= MAX_LINE_CHARS else line[: MAX_LINE_CHARS - 3] + "...")
    return shown, added, removed


def build_summary(old: str, new: str, commit: str | None) -> str:
    shown, added, removed = diff_lines(old, new)
    head = f"Lucy: SOUL.md berubah (+{added} / -{removed} baris)"
    if commit:
        head += f", snapshot {commit}"
    lines = [head]
    flagged = changed_security_sections(old, new)
    if flagged:
        lines.append("ALERT: bagian keamanan berubah: " + "; ".join(flagged))
    lines.append("")
    lines.extend(shown[:MAX_DIFF_LINES])
    if len(shown) > MAX_DIFF_LINES:
        lines.append(f"... (+{len(shown) - MAX_DIFF_LINES} baris lagi)")
    lines.append("")
    lines.append("Rollback: persona_tools.py rollback  (kembali ke snapshot sebelumnya)")
    return "\n".join(lines)


def cmd_pre(args: argparse.Namespace) -> int:
    ensure_repo(args.history)
    first = git(args.history, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode != 0
    msg = "baseline" if first else "pre-change snapshot"
    commit = snapshot(args.soul, args.history, msg)
    print(f"pre: {'snapshot ' + commit if commit else 'unchanged'}")
    return 0


def cmd_post(args: argparse.Namespace) -> int:
    ensure_repo(args.history)
    current = args.soul.read_text(encoding="utf-8")
    previous = last_snapshot(args.history)
    if previous is None:
        snapshot(args.soul, args.history, "baseline")
        return 0
    if previous == current:
        return 0
    commit = None
    if not args.dry_run:
        _, added, removed = diff_lines(previous, current)
        commit = snapshot(args.soul, args.history, f"applied: +{added}/-{removed} lines")
    print(build_summary(previous, current, commit))
    return 0


def cmd_runlog(args: argparse.Namespace) -> int:
    def clean(value: object) -> str:
        return " ".join(str(value).split())[:120]

    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    fields = [stamp, f"job={clean(args.job)}", f"status={args.status}",
              f"proposals={args.proposals}", f"judged={args.judged}"]
    if args.note:
        fields.append(f"note={clean(args.note)}")
    args.runlog.parent.mkdir(parents=True, exist_ok=True)
    with args.runlog.open("a", encoding="utf-8") as fh:
        fh.write("\t".join(fields) + "\n")
    return 0


def cmd_rollback(args: argparse.Namespace) -> int:
    ensure_repo(args.history)
    rev = args.to or "HEAD~1"
    old = git(args.history, "show", f"{rev}:SOUL.md", check=False)
    if old.returncode != 0:
        print(f"rollback: snapshot '{rev}' not found", file=sys.stderr)
        return 2
    with identity_lock(args.soul):
        args.soul.write_text(old.stdout, encoding="utf-8")
        commit = snapshot(args.soul, args.history, f"rollback to {rev}")
    print(f"rollback: restored from {rev}" + (f", snapshot {commit}" if commit else ""))
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--soul", type=Path, default=DEFAULT_SOUL)
    parser.add_argument("--history", type=Path, default=DEFAULT_HISTORY)
    parser.add_argument("--runlog", type=Path, default=DEFAULT_RUNLOG)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pre").set_defaults(func=cmd_pre)
    post = sub.add_parser("post")
    post.add_argument("--dry-run", action="store_true", help="print the summary, commit nothing")
    post.set_defaults(func=cmd_post)
    runlog = sub.add_parser("runlog")
    runlog.add_argument("--job", required=True)
    runlog.add_argument("--status", choices=("ok", "error"), required=True)
    runlog.add_argument("--proposals", type=int, default=0)
    runlog.add_argument("--judged", type=int, default=0)
    runlog.add_argument("--note", default="")
    runlog.set_defaults(func=cmd_runlog)
    rollback = sub.add_parser("rollback")
    rollback.add_argument("--to", default="")
    rollback.set_defaults(func=cmd_rollback)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return args.func(args)
    except (OSError, RuntimeError) as exc:
        print(f"persona_tools: {exc}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
