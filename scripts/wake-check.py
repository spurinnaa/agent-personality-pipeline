#!/usr/bin/env python3
"""Pre-run check of the daily autonomy jobs: decide whether the LLM has to wake up.

The cron expression `*/3` in the day-of-month field restarts every month: after the
31st comes the 1st, one day later. So both jobs run daily and this script, which the
runtime starts before the agent, keeps them asleep until there is work:

  review  at least --hours (72) since the last review that wrote something
  critic  a review wrote to the proposals file after the last verdict of this track

Asleep means the last line printed is {"wakeAgent": false}: the runtime then starts no
model and sends nothing, the same as an agent that answers [SILENT].
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

SLEEP = '{"wakeAgent": false}'
SLACK = 3600  # the scheduler may start a little earlier on the third day
RETRY = 12 * 3600  # a review that wrote nothing in this time has failed
FRESH = 36 * 3600  # the gate refuses evidence older than a day, so judging it is useless


def mtime(path: Path) -> float:
    return path.stat().st_mtime if path.is_file() else 0.0


def review_due(proposals: Path, stamp: Path, hours: float, now: float) -> bool:
    last = mtime(stamp)
    if not last or last > now:  # never ran, or the clock was wrong
        return True
    if now - last >= hours * 3600 - SLACK:
        return True
    return now - last >= RETRY and mtime(proposals) < last


def critic_due(proposals: Path, pending: Path, track: str, now: float) -> bool:
    written = mtime(proposals)
    verdicts = [*pending.glob(f"{track}-*.verdict.json"), *pending.glob(f"done/*-{track}-*.verdict.json")]
    return now - written < FRESH and written > max(map(mtime, verdicts), default=0.0)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("job", choices=["review", "critic"])
    ap.add_argument("--proposals", type=Path, required=True)
    ap.add_argument("--pending", type=Path, required=True)
    ap.add_argument("--track", default="autonomy")
    ap.add_argument("--hours", type=float, default=72)
    ap.add_argument("--now", type=float, default=None, help="unix time, for tests")
    a = ap.parse_args(argv)
    now = time.time() if a.now is None else a.now
    if a.job == "critic":
        print("A new review is waiting." if critic_due(a.proposals, a.pending, a.track, now) else SLEEP)
        return 0
    stamp = a.pending / f"{a.track}-review.last-run"
    if not review_due(a.proposals, stamp, a.hours, now):
        print(SLEEP)
        return 0
    a.pending.mkdir(parents=True, exist_ok=True)
    stamp.write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ\n", time.gmtime(now)), encoding="utf-8")
    print(f"More than {a.hours:g} hours since the last {a.track} review.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
