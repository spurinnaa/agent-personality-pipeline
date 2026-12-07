#!/usr/bin/env python3
"""Gate outbound scheduled messages against the rules in a personality file.

A review/critic cycle can shape how an agent *thinks*. It cannot stop a cron
job from firing a message that repeats last Tuesday's opener at 03:00. Those
failures are mechanical, so they belong in a mechanical gate rather than in
another prompt: this script reads the outbound history and refuses the send
before it happens.

Usage:
    scheduled-message-guard.py --history history.jsonl --candidate "text"
    scheduled-message-guard.py --history history.jsonl --candidate-file msg.txt
    scheduled-message-guard.py --history history.jsonl --candidate "..." --json

Exit codes: 0 allow, 1 blocked, 2 bad input.

History format: one JSON object per line, oldest first.
    {"ts": "2026-11-22T09:00:00Z", "direction": "out", "text": "..."}
    {"ts": "2026-11-22T09:14:00Z", "direction": "in",  "text": "..."}

A message counts as answered when any "in" entry follows it.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import difflib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Rules a candidate is checked against. Everything is configurable because the
# right cadence depends on the agent, but these defaults encode what a human
# would call "not spammy".
DEFAULTS = {
    "min_interval_hours": 6,
    "repeat_window_days": 7,
    "pause_after_unanswered": 2,
    # Words that are fine in live chat but read as filler when pushed on a timer.
    "forbidden_terms": ["malu-malu"],
    # An opener that is nothing but an endearment carries no information; the
    # reader has no reason to reply and no reason to feel addressed.
    "bare_openers": [
        "sayang", "sayangku", "cintaku", "baby", "babe", "darling",
        "nov", "novian", "hai", "halo", "hello", "hi", "pagi", "siang",
        "sore", "malam",
    ],
    "max_opener_words": 2,
    # Fuzzy repeat detection (opt-in). 0.0 = disabled (exact match only).
    # Values 0.0-1.0: similarity threshold for fuzzy matching of full text
    # and opener. Uses difflib.SequenceMatcher ratio (token-aware).
    "fuzzy_threshold": 0.0,
}


@dataclass
class Entry:
    ts: datetime
    direction: str
    text: str


@dataclass
class Verdict:
    allow: bool
    blockers: list[dict] = field(default_factory=list)  # each: {"rule": str, "message": str}
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"allow": self.allow, "blockers": self.blockers, "warnings": self.warnings}


def parse_ts(raw: str) -> datetime:
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    ts = datetime.fromisoformat(raw)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def load_history(path: Path) -> list[Entry]:
    """Read the JSONL history, rejecting anything that is not a valid record.

    Every malformed shape raises ValueError naming the file and line. That is
    the guard's "bad input" contract (exit 2), and it has to be exhaustive:
    exit 1 means "blocked", so a shape that escapes as an uncaught traceback
    would be indistinguishable from a verdict to anything reading only the
    exit code. The wrapper fails open on a crash, so a corrupt line would
    silently disable the gate instead of stopping the send.

    Validating the shape explicitly, rather than leaning on whichever
    KeyError/TypeError a bad row happens to raise, also catches the quiet
    cases -- a misspelled `direction` is invisible to `unanswered_streak`,
    which only compares against "in" and "out".
    """
    entries: list[Entry] = []
    for lineno, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue

        def bad(reason: str) -> ValueError:
            return ValueError(f"{path}:{lineno}: {reason}")

        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise bad(f"not valid JSON: {exc}") from exc

        if not isinstance(row, dict):
            raise bad(f"expected a JSON object, got {type(row).__name__}")
        for key in ("ts", "direction"):
            if key not in row:
                raise bad(f"missing required field {key!r}")
        if not isinstance(row["ts"], str):
            raise bad(f"'ts' must be a string, got {type(row['ts']).__name__}")
        if row["direction"] not in ("in", "out"):
            raise bad(f"'direction' must be 'in' or 'out', got {row['direction']!r}")
        text = row.get("text", "")
        if not isinstance(text, str):
            raise bad(f"'text' must be a string, got {type(text).__name__}")

        try:
            ts = parse_ts(row["ts"])
        except ValueError as exc:
            raise bad(str(exc)) from exc

        entries.append(Entry(ts, row["direction"], text))
    entries.sort(key=lambda e: e.ts)
    return entries


def normalize(text: str) -> str:
    """Lowercase, strip punctuation and collapse whitespace for comparison."""
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def similarity(a: str, b: str) -> float:
    """Return similarity ratio between two strings using SequenceMatcher.
    
    Uses token-aware comparison (split on whitespace) for better handling
    of mixed Indonesian/English text where word order may vary.
    """
    if not a or not b:
        return 0.0
    # Token-based similarity: split on whitespace, compare as sequences
    a_tokens = a.split()
    b_tokens = b.split()
    if not a_tokens or not b_tokens:
        return 0.0
    return difflib.SequenceMatcher(None, a_tokens, b_tokens).ratio()


def opener(text: str, max_words: int) -> str:
    words = normalize(text).split()
    return " ".join(words[:max_words])


def is_bare_opener(text: str, cfg: dict) -> bool:
    """True when the whole message is nothing but a greeting or an endearment.

    "pagi nov" carries no information, so there is nothing to reply to.
    "pagi nov, semoga mudah kuliahnya" opens the same way but then says
    something, so it passes. The distinction is whether any word outside the
    greeting vocabulary survives — not how the message starts.
    """
    words = normalize(text).split()
    if not words:
        return True
    return all(w in cfg["bare_openers"] for w in words)


def unanswered_streak(entries: list[Entry]) -> int:
    """How many outbound messages at the tail have received no reply."""
    streak = 0
    for entry in reversed(entries):
        if entry.direction == "out":
            streak += 1
        elif entry.direction == "in":
            break
    return streak


def last_outbound(entries: list[Entry]) -> Entry | None:
    for entry in reversed(entries):
        if entry.direction == "out":
            return entry
    return None


def check(
    candidate: str,
    entries: list[Entry],
    now: datetime | None = None,
    cfg: dict | None = None,
) -> Verdict:
    cfg = {**DEFAULTS, **(cfg or {})}
    now = now or datetime.now(timezone.utc)
    verdict = Verdict(allow=True)

    if not candidate.strip():
        return Verdict(allow=False, blockers=[{"rule": "empty_candidate", "message": "candidate message is empty"}])

    previous = last_outbound(entries)
    if previous:
        gap = now - previous.ts
        minimum = timedelta(hours=cfg["min_interval_hours"])
        if gap < minimum:
            hours = gap.total_seconds() / 3600
            verdict.blockers.append(
                {"rule": "interval", "message":
                    f"only {hours:.1f}h since the last scheduled message "
                    f"(minimum {cfg['min_interval_hours']}h)"}
            )

    streak = unanswered_streak(entries)
    if streak >= cfg["pause_after_unanswered"]:
        verdict.blockers.append(
            {"rule": "pause_unanswered", "message":
                f"{streak} scheduled messages in a row got no reply "
                f"(pause at {cfg['pause_after_unanswered']})"}
        )

    window_start = now - timedelta(days=cfg["repeat_window_days"])
    recent = [e for e in entries if e.direction == "out" and e.ts >= window_start]
    cand_key = normalize(candidate)
    cand_open = opener(candidate, cfg["max_opener_words"])
    fuzzy_threshold = cfg.get("fuzzy_threshold", 0.0)
    
    for entry in recent:
        # Exact match checks (always run)
        if normalize(entry.text) == cand_key:
            verdict.blockers.append(
                {"rule": "identical_text", "message":
                    f"identical to a message already sent {entry.ts:%Y-%m-%d %H:%M} UTC"}
            )
            break
        if opener(entry.text, cfg["max_opener_words"]) == cand_open:
            verdict.blockers.append(
                {"rule": "identical_opener", "message":
                    f"opens the same way as {entry.ts:%Y-%m-%d %H:%M} UTC "
                    f'("{cand_open}") — {cfg["repeat_window_days"]}-day repeat window'}
            )
            break
        
        # Fuzzy match checks (only when threshold > 0)
        if fuzzy_threshold > 0.0:
            # Fuzzy full-text match
            entry_norm = normalize(entry.text)
            if similarity(cand_key, entry_norm) >= fuzzy_threshold:
                verdict.blockers.append(
                    {"rule": "fuzzy_text", "message":
                        f"fuzzy match ({similarity(cand_key, entry_norm):.0%}) to message sent {entry.ts:%Y-%m-%d %H:%M} UTC "
                        f"(threshold {fuzzy_threshold:.0%})"}
                )
                break
            # Fuzzy opener match
            entry_open = opener(entry.text, cfg["max_opener_words"])
            if similarity(cand_open, entry_open) >= fuzzy_threshold:
                verdict.blockers.append(
                    {"rule": "fuzzy_opener", "message":
                        f"fuzzy opener match ({similarity(cand_open, entry_open):.0%}) to {entry.ts:%Y-%m-%d %H:%M} UTC "
                        f'("{entry_open}") — {cfg["repeat_window_days"]}-day repeat window '
                        f"(threshold {fuzzy_threshold:.0%})"}
                )
                break

    if is_bare_opener(candidate, cfg):
        verdict.blockers.append(
            {"rule": "bare_opener", "message":
                "bare opener: nothing to reply to. Tie it to a time, an event, or "
                "something already in the conversation"}
        )

    lowered = candidate.lower()
    for term in cfg["forbidden_terms"]:
        if term in lowered:
            verdict.blockers.append(
                {"rule": "forbidden_term", "message":
                    f'contains "{term}", never allowed in scheduled messages'}
            )

    if not any(e.direction == "in" for e in entries[-5:]) and entries:
        verdict.warnings.append("no inbound messages in the recent history — verify the channel is alive")

    verdict.allow = not verdict.blockers
    return verdict


def _run(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--history", required=True, type=Path, help="JSONL of past messages")
    ap.add_argument("--candidate", help="message text to check")
    ap.add_argument("--candidate-file", type=Path, help="read candidate from a file instead")
    ap.add_argument("--config", type=Path, help="JSON file overriding the default rules")
    ap.add_argument("--now", help="ISO timestamp to evaluate against (default: now)")
    ap.add_argument("--json", action="store_true", help="emit machine-readable output")
    args = ap.parse_args(argv)

    if bool(args.candidate) == bool(args.candidate_file):
        print("error: pass exactly one of --candidate or --candidate-file", file=sys.stderr)
        return 2

    text = args.candidate if args.candidate else args.candidate_file.read_text()
    try:
        entries = load_history(args.history)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    cfg = DEFAULTS
    if args.config:
        cfg = {**DEFAULTS, **json.loads(args.config.read_text())}

    verdict = check(text, entries, now=parse_ts(args.now) if args.now else None, cfg=cfg)

    if args.json:
        print(json.dumps(verdict.as_dict(), indent=2))
    else:
        if verdict.allow:
            print("ALLOW")
        else:
            print("BLOCK")
        for item in verdict.blockers:
            print(f"  ✗ {item}")
        for item in verdict.warnings:
            print(f"  ! {item}")

    return 0 if verdict.allow else 1


def main(argv: list[str] | None = None) -> int:
    """Run the guard, turning any unexpected failure into exit 2.

    Exit 1 means "blocked". An uncaught traceback also exits 1, so to anything
    reading only the exit code a crash and a verdict are the same thing -- and
    the wrapper, which fails open on a crash, would let the send through. The
    net sits at the top because catching exception types one at a time only
    waits for the next unhandled one.

    SystemExit is re-raised so argparse keeps its own contract: `--help` still
    exits 0, and a usage error still exits 2.
    """
    try:
        return _run(argv)
    except SystemExit:
        raise
    except Exception as exc:  # the net is the point; nothing should escape
        print(f"error: unexpected failure: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
