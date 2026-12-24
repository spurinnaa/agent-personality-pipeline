"""wake-check.py: daily jobs, but a real review only every 72 hours."""
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "wake-check.py"
SLEEP = '{"wakeAgent": false}'


class WakeCheckTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.proposals = self.dir / "autonomy-proposals.md"
        self.pending = self.dir / "pending"

    def awake(self, job, moment):
        proc = subprocess.run([sys.executable, str(SCRIPT), job, "--proposals", str(self.proposals), "--pending",
                               str(self.pending), "--now", str(moment.timestamp())], capture_output=True, text=True, check=True)
        if job == "review" and proc.stdout.strip() != SLEEP:
            self.touch(self.pending / "autonomy-review.last-run", moment)
        return proc.stdout.strip().splitlines()[-1] != SLEEP

    def touch(self, path, moment):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
        os.utime(path, (moment.timestamp(),) * 2)

    def run_days(self, start, days, works=lambda day: True):
        """Simulate the daily 21:00 job; a review that works writes its proposals 5 minutes later."""
        ran = []
        for n in range(days):
            moment = start + timedelta(days=n)
            if self.awake("review", moment):
                ran.append(moment.day)
                if works(moment.day):
                    self.touch(self.proposals, moment + timedelta(minutes=5))
        return ran

    def test_every_third_day_also_over_the_end_of_a_month(self):
        # `*/3` runs on the 28th, 31st, 1st, 4th: two reviews in two days
        start = datetime(2026, 12, 28, 21, tzinfo=timezone.utc)
        self.assertEqual(self.run_days(start, 10), [28, 31, 3, 6])

    def test_a_review_that_wrote_nothing_is_tried_again_the_next_day(self):
        start = datetime(2026, 12, 10, 21, tzinfo=timezone.utc)
        self.assertEqual(self.run_days(start, 8, works=lambda day: day != 13), [10, 13, 14, 17])

    def test_a_start_one_second_early_still_counts(self):
        start = datetime(2026, 12, 10, 21, tzinfo=timezone.utc)
        self.run_days(start, 1)
        self.assertFalse(self.awake("review", start + timedelta(hours=48)))
        self.assertTrue(self.awake("review", start + timedelta(hours=72, seconds=-1)))

    def test_a_stamp_from_the_future_does_not_stop_the_reviews(self):
        now = datetime(2026, 12, 10, 21, tzinfo=timezone.utc)
        self.touch(self.pending / "autonomy-review.last-run", now + timedelta(days=400))
        self.assertTrue(self.awake("review", now))

    def test_critic_wakes_only_for_a_review_it_has_not_judged(self):
        review = datetime(2026, 12, 10, 21, tzinfo=timezone.utc)
        critic = review + timedelta(hours=1)
        self.assertFalse(self.awake("critic", critic))  # no review yet
        self.touch(self.proposals, review)
        self.assertTrue(self.awake("critic", critic))
        self.touch(self.pending / "personality-2026-12-10.verdict.json", critic)  # the other track
        self.assertTrue(self.awake("critic", critic + timedelta(days=1)))
        self.touch(self.pending / "done" / "20261210T223500Z-autonomy-2026-12-10.verdict.json", critic)
        self.assertFalse(self.awake("critic", critic + timedelta(days=1)))
        self.touch(self.proposals, critic + timedelta(hours=1))
        self.assertFalse(self.awake("critic", critic + timedelta(days=3)))  # too old for the gate


if __name__ == "__main__":
    unittest.main()
