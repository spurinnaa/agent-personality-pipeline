#!/usr/bin/env python3
"""Cron step after the critic, without an LLM: run the apply gate and report what it really did.

Looks in the pending dir for `<track>-<date>.verdict.json` of today or yesterday, runs
apply-gate.py --apply on it and moves the files to `pending/done/`.

  * change committed      -> stdout (the runtime delivers it) shows the committed lines
  * rejected, stale, none -> one line in the log, nothing on stdout, so no chat message
  * gate itself broken    -> log and one line on stdout, so a dead gate is noticed

Files touched in the last --settle minutes are left alone: the critic may still be writing.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

GATE = Path(__file__).resolve().parent / "apply-gate.py"
MAX_LINES = 20  # of the committed diff, shown in the message


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True).stdout.strip()


def judge(a, verdict: Path, patch: Path, day: str) -> tuple[str, str]:
    """Run the gate for one verdict file; returns (result, detail)."""
    try:
        age = (datetime.now(timezone.utc).date() - date.fromisoformat(day)).days
        inside = json.loads(verdict.read_text(encoding="utf-8")).get("date")
    except (ValueError, OSError, AttributeError) as exc:
        return "rejected", f"unreadable verdict: {exc}"
    if age not in (0, 1) or inside != day:
        return "rejected", f"stale or misdated: file {day}, content {inside}"
    repo = a.identity.resolve().parent
    before = git(repo, "rev-parse", "HEAD")
    cmd = [sys.executable, str(GATE), "--apply", "--track", a.track, "--verdict", str(verdict), "--patch", str(patch),
           "--identity", str(a.identity), "--config", str(a.config), "--proposals", str(a.proposals),
           "--out", str(a.pending / "done" / "candidates")]
    for flag, value in (("--state-db", a.state_db), ("--baseline", a.baseline)):
        cmd += [flag, str(value)] if value else []
    proc = subprocess.run(cmd, capture_output=True, text=True)
    output = (proc.stdout + proc.stderr).strip()
    if proc.returncode > 1 or "Traceback" in proc.stderr:
        return "broken", output[-500:]
    if proc.returncode:
        return "rejected", output[-500:]
    after = git(repo, "rev-parse", "HEAD")
    return ("applied", after) if after != before else ("nothing", output)


def message(a, commit: str) -> str:
    """What changed, read back from the commit, not from what the critic says it did."""
    shown = git(a.identity.resolve().parent, "show", "-U0", "--format=", commit).split("\n")
    lines = [x for x in shown if x[:1] in "+-" and x[:3] not in ("+++", "---") and x.strip("+- ")]
    more = [f"... and {len(lines) - MAX_LINES} more lines"] if len(lines) > MAX_LINES else []
    return "\n".join([f"{a.track.capitalize()} change applied ({commit[:8]})", *lines[:MAX_LINES], *more,
                      "Undo: scripts/rollback.sh"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--track", choices=["personality", "autonomy"], required=True)
    for name in ("--pending", "--identity", "--proposals", "--config", "--log"):
        ap.add_argument(name, type=Path, required=True)
    ap.add_argument("--state-db", type=Path)
    ap.add_argument("--baseline", type=Path)
    ap.add_argument("--settle", type=float, default=10, help="minutes a file must be untouched")
    a = ap.parse_args(argv)
    for verdict in sorted(a.pending.glob(f"{a.track}-????-??-??.verdict.json")):
        day = verdict.name[len(a.track) + 1:][:10]
        patch = a.pending / f"{a.track}-{day}.patch"
        files = [f for f in (verdict, patch) if f.exists()]
        if any(time.time() - f.stat().st_mtime < a.settle * 60 for f in files):
            continue
        result, detail = judge(a, verdict, patch, day)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        (a.pending / "done").mkdir(parents=True, exist_ok=True)
        for f in files:
            f.rename(a.pending / "done" / f"{stamp}-{f.name}")
        with a.log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": stamp, "track": a.track, "verdict": day, "result": result, "detail": detail}) + "\n")
        if result == "applied":
            print(message(a, detail))
        elif result == "broken":
            print(f"Apply gate failed for {a.track} {day}; nothing was changed. See {a.log}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
