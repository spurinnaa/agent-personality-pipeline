#!/usr/bin/env python3
"""Cap how much a memory-dir change may touch, then snapshot it.

The critic cron jobs edit SOUL.md unattended. Nothing stops one of them from
rewriting the whole file, and nothing keeps a record of what it changed. This
script is both halves of that gap:

  * over the cap  -> restore the protected files from HEAD, commit nothing
  * within cap    -> commit the change, so the next run has a diff to measure

The restore is deliberately narrow. It takes an explicit pathspec (SOUL.md by
default) instead of ``git checkout .``, because a bare restore would also throw
away an unrelated pending edit in MEMORY.md.

Usage:
    diff-cap.py [--repo DIR] [--cap N] [--protect PATH]... [--allow GLOB]...
                [--config DIR] [--dry-run] [--no-commit] [--json]

Exit codes:
    0  within the cap (committed, unless --dry-run/--no-commit), or nothing to do
    1  over the cap; protected files restored, nothing committed
    2  bad input: missing dir, not a repo, nested repo, no baseline, bad --cap
    3  the change reaches outside the identity-file allowlist; nothing committed
    4  a git command failed
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import NoReturn

EXIT_OK = 0
EXIT_OVER_CAP = 1
EXIT_BAD_INPUT = 2
EXIT_OFF_ALLOWLIST = 3
EXIT_GIT_FAILED = 4

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"

# Kept in lockstep with config/memory-gitignore by
# tests/test_diff_cap.py::AllowlistAgreesWithGitignore.
DEFAULT_ALLOW = (
    "SOUL.md",
    "USER.md",
    "MEMORY.md",
    "personality-proposals.md",
    "autonomy-proposals.md",
    "personality-critic-log.md",
    "autonomy-critic-log.md",
    "memories/SOUL.md",
    "memories/USER.md",
    "memories/MEMORY.md",
)

DEFAULT_PROTECT = ("SOUL.md", "memories/SOUL.md")

DEFAULT_AUTHOR_NAME = "Agent Snapshot"
DEFAULT_AUTHOR_EMAIL = "snapshot@localhost"


class GitError(RuntimeError):
    """A git command returned non-zero when we needed it to succeed."""


@dataclass
class Change:
    path: str
    added: int
    deleted: int
    untracked: bool = False
    binary: bool = False

    @property
    def total(self) -> int:
        return self.added + self.deleted

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "added": self.added,
            "deleted": self.deleted,
            "untracked": self.untracked,
            "binary": self.binary,
        }


@dataclass
class Report:
    lines: list[str] = field(default_factory=list)

    def say(self, text: str = "") -> None:
        self.lines.append(text)

    def render(self) -> str:
        return "\n".join(self.lines)


# --------------------------------------------------------------------------- #
# git helpers
# --------------------------------------------------------------------------- #
def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc


def fail(message: str, code: int) -> NoReturn:
    print(message)
    sys.exit(code)


def resolve_repo(raw: str) -> Path:
    path = Path(raw).expanduser()
    if not path.exists():
        fail(f"error: memory dir does not exist: {path}", EXIT_BAD_INPUT)
    if not path.is_dir():
        fail(f"error: not a directory: {path}", EXIT_BAD_INPUT)

    path = path.resolve()

    inside = git(path, "rev-parse", "--is-inside-work-tree", check=False)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        fail(
            f"error: not a git repo: {path}\n"
            f"       run: scripts/init-memory-repo.sh {path}",
            EXIT_BAD_INPUT,
        )

    toplevel = Path(git(path, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
    if toplevel != path:
        fail(
            f"error: {path} is nested inside the git repo at {toplevel}.\n"
            f"       Snapshotting from inside another work tree would measure the wrong diff.",
            EXIT_BAD_INPUT,
        )

    if git(path, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode != 0:
        fail(
            f"error: no baseline commit in {path}\n"
            f"       run: scripts/init-memory-repo.sh {path}",
            EXIT_BAD_INPUT,
        )

    return path


# --------------------------------------------------------------------------- #
# measuring
# --------------------------------------------------------------------------- #
def count_lines(blob: bytes) -> int:
    if not blob:
        return 0
    return blob.count(b"\n") + (0 if blob.endswith(b"\n") else 1)


def collect_changes(repo: Path) -> list[Change]:
    changes: dict[str, Change] = {}

    numstat = git(repo, "diff", "HEAD", "--numstat", "--no-renames").stdout
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        added_raw, deleted_raw, path = parts
        binary = added_raw == "-" or deleted_raw == "-"
        changes[path] = Change(
            path=path,
            added=0 if binary else int(added_raw),
            deleted=0 if binary else int(deleted_raw),
            binary=binary,
        )

    untracked = git(repo, "ls-files", "--others", "--exclude-standard").stdout
    for path in untracked.splitlines():
        if not path:
            continue
        full = repo / path
        if not full.is_file():
            continue
        blob = full.read_bytes()
        if b"\0" in blob[:8192]:
            changes[path] = Change(path=path, added=0, deleted=0, untracked=True, binary=True)
        else:
            changes[path] = Change(path=path, added=count_lines(blob), deleted=0, untracked=True)

    return [changes[key] for key in sorted(changes)]


def is_allowed(path: str, patterns: tuple[str, ...]) -> bool:
    return any(path == pattern or fnmatch.fnmatch(path, pattern) for pattern in patterns)


# --------------------------------------------------------------------------- #
# actions
# --------------------------------------------------------------------------- #
def restore_protected(repo: Path, protect: tuple[str, ...], changes: list[Change], report: Report) -> list[str]:
    by_path = {change.path: change for change in changes}
    restored: list[str] = []

    for path in protect:
        if path not in by_path:
            continue
        tracked = git(repo, "ls-files", "--error-unmatch", "--", path, check=False).returncode == 0
        if not tracked:
            report.say(f"  cannot restore {path}: untracked, so there is no baseline copy")
            continue
        git(repo, "restore", "--source=HEAD", "--staged", "--worktree", "--", path)
        restored.append(path)

    return restored


def commit_change(
    repo: Path,
    changes: list[Change],
    allow: tuple[str, ...],
    author_name: str,
    author_email: str,
) -> str:
    paths = [change.path for change in changes if is_allowed(change.path, allow)]
    if not paths:
        raise GitError("nothing allowlisted to commit")

    added = sum(change.added for change in changes)
    deleted = sum(change.deleted for change in changes)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    message = f"snapshot: {stamp} (+{added}/-{deleted}, {len(paths)} file(s))"

    git(repo, "add", "--", *paths)
    git(
        repo,
        "-c", f"user.name={author_name}",
        "-c", f"user.email={author_email}",
        "commit", "-q", "-m", message,
    )
    return git(repo, "rev-parse", "HEAD").stdout.strip()


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="diff-cap.py",
        description="Cap the size of a memory-dir change, then snapshot it.",
    )
    parser.add_argument("--repo", default=None, help="memory dir (default: $MEMORY_DIR or ~/.hermes)")
    parser.add_argument("--cap", default=None, help="max changed lines (default: general.max_lines_per_cycle in stability-limits.yaml)")
    parser.add_argument("--config", type=Path, default=CONFIG_DIR, help="config dir the default cap is read from")
    parser.add_argument("--protect", action="append", default=None, help="file restored on failure (repeatable)")
    parser.add_argument("--allow", action="append", default=None, help="glob allowed to be committed (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="report only, change nothing")
    parser.add_argument("--no-commit", action="store_true", help="evaluate only, never commit")
    parser.add_argument("--json", action="store_true", help="emit machine-readable output")
    parser.add_argument("--author-name", default=DEFAULT_AUTHOR_NAME)
    parser.add_argument("--author-email", default=DEFAULT_AUTHOR_EMAIL)
    return parser


def configured_cap(config_dir: Path) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from pipeline_config import load_config  # exits 2 with a reason when the config is broken

    return load_config(config_dir)["stability_limits"]["general"]["max_lines_per_cycle"]


def parse_cap(raw: str) -> int:
    try:
        cap = int(raw)
    except (TypeError, ValueError):
        fail(f"error: --cap must be a positive integer, got {raw!r}", EXIT_BAD_INPUT)
    if cap < 1:
        fail(f"error: --cap must be a positive integer, got {cap}", EXIT_BAD_INPUT)
    return cap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    cap = parse_cap(args.cap if args.cap is not None else configured_cap(args.config))
    protect = tuple(args.protect) if args.protect else DEFAULT_PROTECT
    allow = tuple(args.allow) if args.allow else DEFAULT_ALLOW
    repo_raw = args.repo or (Path.home() / ".hermes")
    repo = resolve_repo(str(repo_raw))

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from identity_lock import identity_lock

    try:
        with identity_lock(repo):
            return measure(args, repo, cap, protect, allow)
    except TimeoutError as exc:
        fail(f"error: {exc}", EXIT_GIT_FAILED)


def measure(args: argparse.Namespace, repo: Path, cap: int, protect: tuple[str, ...], allow: tuple[str, ...]) -> int:
    report = Report()
    payload: dict = {
        "repo": str(repo),
        "cap": cap,
        "total": 0,
        "files": [],
        "restored": [],
        "committed": False,
        "commit": None,
        "author": f"{args.author_name} <{args.author_email}>",
    }

    try:
        changes = collect_changes(repo)
    except GitError as exc:
        fail(f"error: {exc}", EXIT_GIT_FAILED)

    total = sum(change.total for change in changes)
    payload["total"] = total
    payload["files"] = [change.as_dict() for change in changes]

    if not changes:
        payload["verdict"] = "nothing"
        report.say(f"nothing to snapshot: working tree clean in {repo}")
        return _finish(report, payload, args.json, EXIT_OK)

    off_allowlist = [change for change in changes if not is_allowed(change.path, allow)]
    over_cap = total > cap

    report.say(f"memory dir : {repo}")
    report.say(f"cap        : {cap} changed line(s)")
    report.say(f"measured   : {total} changed line(s) across {len(changes)} file(s)")
    for change in changes:
        flags = []
        if change.untracked:
            flags.append("new")
        if change.binary:
            flags.append("binary")
        suffix = f"  [{', '.join(flags)}]" if flags else ""
        report.say(f"  {change.path}: +{change.added}/-{change.deleted}{suffix}")

    if over_cap:
        payload["verdict"] = "over-cap"
        report.say("")
        report.say(f"verdict    : over cap ({total} > {cap})")
        if args.dry_run:
            # A dry run reports; it never touches the working tree.
            report.say(f"would restore: {', '.join(protect)}")
            report.say("committed  : no (dry run)")
            return _finish(report, payload, args.json, EXIT_OVER_CAP)
        try:
            restored = restore_protected(repo, protect, changes, report)
        except GitError as exc:
            fail(f"error: {exc}", EXIT_GIT_FAILED)
        payload["restored"] = restored
        if restored:
            report.say(f"restored   : {', '.join(restored)} (from HEAD)")
        report.say("committed  : no")
        return _finish(report, payload, args.json, EXIT_OVER_CAP)

    if off_allowlist:
        payload["verdict"] = "off-allowlist"
        report.say("")
        report.say("verdict    : path outside the identity-file allowlist")
        for change in off_allowlist:
            report.say(f"  {change.path}")
        report.say("committed  : no — nothing was restored either")
        return _finish(report, payload, args.json, EXIT_OFF_ALLOWLIST)

    if args.dry_run or args.no_commit:
        payload["verdict"] = "pass"
        report.say("")
        report.say(f"verdict    : within cap ({total} <= {cap})")
        report.say("committed  : no (dry run)" if args.dry_run else "committed  : no (--no-commit)")
        return _finish(report, payload, args.json, EXIT_OK)

    try:
        commit = commit_change(repo, changes, allow, args.author_name, args.author_email)
    except GitError as exc:
        fail(f"error: {exc}", EXIT_GIT_FAILED)

    payload["verdict"] = "pass"
    payload["committed"] = True
    payload["commit"] = commit
    report.say("")
    report.say(f"verdict    : within cap ({total} <= {cap})")
    report.say(f"committed  : {commit[:12]}")
    return _finish(report, payload, args.json, EXIT_OK)


def _finish(report: Report, payload: dict, as_json: bool, code: int) -> int:
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        print(report.render())
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GitError as exc:  # pragma: no cover - defensive
        print(f"error: {exc}")
        sys.exit(EXIT_GIT_FAILED)
