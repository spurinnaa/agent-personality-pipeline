#!/usr/bin/env python3
"""Example: gate a template-pool sender through the guard.

Copy next to your sender and adjust the paths. This is the piece that
actually stops drift -- the guard on its own is just a script nobody calls.

Design notes worth keeping when you adapt this:

1. **Fail-open on infrastructure error, fail-closed on a verdict.**
   If the guard is missing or crashes, allow the send and log loudly. A bug in
   the safety filter must not become permanent silence -- that is
   indistinguishable from the agent being broken. But when the guard returns
   an explicit block, respect it: that verdict came from working rules.

   The subtlety is that a crash and a block both exit 1. An uncaught exception
   in the guard exits 1 exactly like `sys.exit(1)` does, so the exit code alone
   cannot carry the decision. What separates them is the payload: a real
   verdict is the JSON object the guard prints under `--json`, with
   `allow: false`. Exit 1 without one is a crash, and is treated as such.
   Treating every exit 1 as a block turns a broken guard into a mute agent.

2. **Rebuild history when a send lands.**
   Cache the JSONL for a few minutes to avoid re-querying SQLite on every
   candidate, but invalidate on `chat_history` mtime change. A stale cache
   makes the interval and repeat checks evaluate data from before the last
   message, so they pass when they should block.

3. **Record blocked candidates separately.**
   Append to history only AFTER a successful send. Logging a blocked candidate
   as if it were sent pollutes both the interval and the repeat window.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

# --- adjust these ---------------------------------------------------------
GUARD = Path(__file__).resolve().parent / "scheduled-message-guard.py"
ADAPTER = Path(__file__).resolve().parent / "history-adapter.py"
CONFIG = Path(__file__).resolve().parents[1] / "config" / "scheduled-message-guard.json"  # optional
CHAT_HISTORY = Path.home() / ".agent" / "chat_history.json"
STATE_DB = Path.home() / ".agent" / "state.db"
CACHE = Path.home() / ".agent" / "guard_history.jsonl"
DECISION_LOG = Path.home() / ".agent" / "guard-decisions.log"
CACHE_MAX_AGE_SECONDS = 300
# ----------------------------------------------------------------------------


def _hash(text: str) -> str:
    """Return first 8 chars of SHA256 for logging (never the message text)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def log_decision(verdict: str, rule: str, text: str) -> None:
    """Write structured JSONL entry to decision log."""
    try:
        DECISION_LOG.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        entry = {
            "ts": stamp,
            "verdict": verdict,
            "rule": rule,
            "hash": _hash(text),
        }
        with DECISION_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _cache_is_fresh() -> bool:
    if not CACHE.exists():
        return False
    try:
        age = datetime.now(timezone.utc).timestamp() - CACHE.stat().st_mtime
        if age > CACHE_MAX_AGE_SECONDS:
            return False
        return CHAT_HISTORY.stat().st_mtime <= CACHE.stat().st_mtime
    except OSError:
        return False


def build_history(force: bool = False) -> Path | None:
    if not force and _cache_is_fresh():
        return CACHE
    cmd = [sys.executable, str(ADAPTER), "--chat-history", str(CHAT_HISTORY),
           "--out", str(CACHE)]
    if STATE_DB.exists():
        cmd += ["--state-db", str(STATE_DB)]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        log_decision("ERROR", "adapter-error", str(exc))
        return CACHE if CACHE.exists() else None
    if res.returncode != 0:
        log_decision("ERROR", "adapter-fail", f"rc={res.returncode} {res.stderr.strip()[:200]}")
        return CACHE if CACHE.exists() else None
    return CACHE


def parse_verdict(stdout: str) -> dict | None:
    """Return the guard's JSON verdict, or None when there isn't one.

    The wrapper always calls the guard with `--json`, so a guard that decided
    something always prints an object. Anything else -- a traceback, an empty
    stream, a bare string -- means the process died before it could decide.
    """
    try:
        payload = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def config_args() -> list[str]:
    """`--config FILE` when the file exists and can be used.

    The guard dies on a config it cannot parse, and a dead guard means every send
    is allowed. So a broken file is logged and the guard runs with its defaults.
    """
    if not CONFIG.exists():
        return []
    try:
        if not isinstance(json.loads(CONFIG.read_text(encoding="utf-8")), dict):
            raise ValueError("not a JSON object")
    except (OSError, ValueError) as exc:
        log_decision("ERROR", "config-unusable", str(exc))
        return []
    return ["--config", str(CONFIG)]


def allow_send(text: str) -> tuple[bool, str]:
    if not GUARD.exists():
        log_decision("ALLOW", "guard-missing", text)
        return True, "guard-missing"
    history = build_history()
    if history is None:
        log_decision("ALLOW", "history-unavailable", text)
        return True, "history-unavailable"
    try:
        res = subprocess.run(
            [sys.executable, str(GUARD), "--history", str(history),
             "--candidate", text, "--json", *config_args()],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log_decision("ALLOW", "guard-error", str(exc))
        return True, "guard-error"

    verdict = parse_verdict(res.stdout)

    if res.returncode == 1 and verdict is not None and verdict.get("allow") is False:
        # Extract the rule that fired (first blocker)
        blockers = verdict.get("blockers") or []
        rule = blockers[0].get("rule", "unknown") if blockers else "unknown"
        reason = "; ".join(b.get("message", "") for b in blockers) or "blocked"
        log_decision("BLOCK", rule, text)
        return False, reason
    if res.returncode == 1:
        # Exit 1 with no readable verdict is a crash, not a decision -- an
        # uncaught exception exits 1 too. Fail open so that a bug in the rules
        # cannot mute the agent, and log the stderr so the bug stays visible.
        detail = res.stderr.strip().splitlines()
        tail = detail[-1][:200] if detail else "no output"
        log_decision("ALLOW", "guard-error", f"rc=1 without a verdict ({tail})")
        return True, "guard-error"
    if res.returncode == 0:
        log_decision("ALLOW", "ok", text)
        return True, "ok"
    log_decision("ALLOW", f"guard-rc-{res.returncode}", f"unexpected rc={res.returncode}")
    return True, f"guard-rc-{res.returncode}"


def print_summary() -> None:
    """Read decision log and print block rate per rule."""
    if not DECISION_LOG.exists():
        print("no entries in decision log")
        return

    rules: dict[str, dict[str, int]] = defaultdict(lambda: {"block": 0, "allow": 0})
    total_block = 0
    total_allow = 0

    try:
        for line in DECISION_LOG.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            rule = entry.get("rule", "unknown")
            verdict = entry.get("verdict", "UNKNOWN")
            if verdict == "BLOCK":
                rules[rule]["block"] += 1
                total_block += 1
            elif verdict == "ALLOW":
                rules[rule]["allow"] += 1
                total_allow += 1
    except OSError:
        print("error reading decision log")
        return

    if not rules:
        print("no entries in decision log")
        return

    # Print table
    print(f"{'Rule':<20} {'Blocks':>6} {'Allows':>6} {'Total':>6} {'Block Rate':>10}")
    print("-" * 58)
    for rule in sorted(rules.keys()):
        b = rules[rule]["block"]
        a = rules[rule]["allow"]
        t = b + a
        rate = (b / t * 100) if t > 0 else 0
        print(f"{rule:<20} {b:>6} {a:>6} {t:>6} {rate:>9.1f}%")
    print("-" * 58)
    total = total_block + total_allow
    total_rate = (total_block / total * 100) if total > 0 else 0
    print(f"{'TOTAL':<20} {total_block:>6} {total_allow:>6} {total:>6} {total_rate:>9.1f}%")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--summary":
        print_summary()
        raise SystemExit(0)

    candidate = " ".join(sys.argv[1:])
    if not candidate:
        print("usage: send-guard-wrapper.py <candidate text>", file=sys.stderr)
        print("       send-guard-wrapper.py --summary", file=sys.stderr)
        raise SystemExit(2)
    allowed, reason = allow_send(candidate)
    print(json.dumps({"allow": allowed, "reason": reason}, ensure_ascii=False))
    raise SystemExit(0 if allowed else 1)
