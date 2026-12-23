import contextlib
import io
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import maturation_publish as mp  # noqa: E402

PROPOSALS = """## 2026-12-10 - Autonomy Maturation Review
**Evidence:** UNIQUE-CONVERSATION-SENTENCE appears here
**Proposed Change 1:** a
**Proposed Change 2:** b
## 2026-12-09 - Autonomy Maturation Review
**Proposed Change 1:** old
"""

CRITIC = """## 2026-12-10 - Autonomy Maturation Review
VERDICT: APPROVE proposal_id=P1 rule=Change Quality
VERDICT: REJECT proposal_id=P2 rule=Evidence Standards
## Verdict: IGNORED-ELSEWHERE
VERDICT: APPROVE proposal_id=P3 rule=Change Quality
"""


LATE = 23 * 60  # a review at 23:00, its critic after midnight


class PublishTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.history = self.home / "persona-history"
        self.runlog = self.home / "run.log"

    def tearDown(self):
        self._tmp.cleanup()

    def build(self, date, start=LATE):
        return mp.build_log(date, self.home, self.history, self.runlog, skip_tests=True, start=start)

    def test_nothing_new_means_no_document(self):
        text, stats = self.build("2026-12-11")
        self.assertIsNone(text)
        self.assertEqual(stats, {})

    def test_counts_proposals_and_verdicts_for_the_date_only(self):
        (self.home / "autonomy-proposals.md").write_text(PROPOSALS, encoding="utf-8")
        (self.home / "autonomy-critic-log.md").write_text(CRITIC, encoding="utf-8")
        text, stats = self.build("2026-12-10")
        self.assertEqual(stats["proposals"], 2)
        self.assertIn("| autonomy | 2 | 1 | 1 |", text)
        self.assertIn("| personality | 0 | n/a | n/a |", text)

    def test_document_never_copies_source_text(self):
        (self.home / "autonomy-proposals.md").write_text(PROPOSALS, encoding="utf-8")
        text, _ = self.build("2026-12-10")
        self.assertNotIn("UNIQUE-CONVERSATION-SENTENCE", text)

    def test_run_log_alone_counts_as_content(self):
        self.runlog.write_text("2026-12-11T13:00:01Z\tjob=critic\tstatus=ok\tproposals=0\tjudged=0\n"
                               "2026-12-11T23:10:01Z\tjob=review\tstatus=error\tproposals=0\tjudged=0\n",
                               encoding="utf-8")
        text, _ = self.build("2026-12-11", start=360)
        self.assertIn("Job runs: 1 ok, 1 error", text)

    def verdicts(self, *lines):
        return mp.count_verdicts("\n".join(["## 2026-12-10 - Critic", *lines]) + "\n", "2026-12-10")

    def test_prose_about_approval_is_never_an_approval(self):
        for line in ("Verdict: not approved", "Decision: the approval was rejected", "**Decision: APPROVED (2 changes)**",
                     "### Change 1: first - APPROVED", "The line VERDICT: APPROVE proposal_id=P1 rule=x is the format",
                     "VERDICT: APPROVE", "VERDICT: APPROVED proposal_id=P1 rule=x", "VERDICT: APPROVE proposal_id=P1 rule=",
                     "verdict: approve proposal_id=P1 rule=x"):
            with self.subTest(line):
                self.assertIsNone(self.verdicts(line))
                self.assertEqual(self.verdicts(line, "VERDICT: REJECT proposal_id=P9 rule=Change Quality"), (0, 1))

    def test_structured_lines_are_counted_per_proposal(self):
        self.assertEqual(self.verdicts("VERDICT: APPROVE proposal_id=P1 rule=Change Quality",
                                       "- VERDICT: REJECT proposal_id=P2 rule=Anti-Sycophancy",
                                       "`VERDICT: APPROVE proposal_id=P3 rule=Evidence Standards`"), (2, 1))
        self.assertEqual(self.verdicts("VERDICT: APPROVE proposal_id=P1 rule=Change Quality",
                                       "VERDICT: REJECT proposal_id=P1 rule=Change Quality"), (0, 1))

    def test_the_prompts_ask_for_the_line_that_is_parsed(self):
        for track in ("personality", "autonomy"):
            prompt = (mp.REPO / "prompts" / f"{track}-critic.md").read_text(encoding="utf-8")
            for verdict, want in (("APPROVE", (1, 0)), ("REJECT", (0, 1))):
                form = f"VERDICT: {verdict} proposal_id=<id> rule=<rule>"
                self.assertIn(f"`{form}`", prompt)
                self.assertEqual(self.verdicts(form), want)

    def test_cycle_window_straddles_midnight(self):
        self.assertTrue(mp.in_window("2026-12-10T23:00:01Z", "2026-12-10", LATE))
        self.assertTrue(mp.in_window("2026-12-11T00:10:00+00:00", "2026-12-10", LATE))
        self.assertFalse(mp.in_window("2026-12-10T22:59:59Z", "2026-12-10", LATE))
        self.assertFalse(mp.in_window("2026-12-11T23:00:00Z", "2026-12-10", LATE))
        self.assertFalse(mp.in_window("garbage", "2026-12-10", LATE))

    def test_window_follows_the_configured_schedule(self):
        def schedules(**times):
            return {"personality_review": "0 6 * * 0", "autonomy_review": "0 21 * * *", **times}
        for jobs, start in [({}, 360), ({"personality_review": "30 23 * * *"}, 1260), ({"personality_review": "*/5 * * * *"}, 0),
                            ({"personality_review": "15 4,16 * * *"}, 255)]:
            self.assertEqual(mp.cycle_start(schedules(**jobs)), start, jobs)
        # same moment, other schedule, other cycle
        self.assertTrue(mp.in_window("2026-12-10T07:30:00Z", "2026-12-10", 360))
        self.assertTrue(mp.in_window("2026-12-10T07:30:00Z", "2026-12-09", 1260))
        early = datetime(2026, 12, 11, 0, 30, tzinfo=timezone.utc)
        self.assertEqual(mp.default_cycle_date(360, early), "2026-12-10")
        self.assertEqual(mp.default_cycle_date(0, early), "2026-12-11")

    def test_schedule_is_read_from_the_config_dir(self):
        shipped = (mp.REPO / "config" / "cron-schedules.yaml.example").read_text(encoding="utf-8")
        self.assertEqual(mp.cycle_start(mp.load_schedules(mp.REPO / "config")), 360)
        target = self.home / "cron-schedules.yaml"
        target.write_text(shipped.replace('"0 6 * * 0"', '"45 5 * * *"'), encoding="utf-8")
        self.assertEqual(mp.cycle_start(mp.load_schedules(self.home)), 345)
        for broken in (shipped.replace('"0 6 * * 0"', '"0 6 * *"'), shipped.replace("apply_gate:", "gate:"), "autonomy_review: 5"):
            target.write_text(broken, encoding="utf-8")
            with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
                mp.load_schedules(self.home)
            self.assertEqual(stop.exception.code, 2)

    def test_runlog_after_midnight_belongs_to_previous_cycle(self):
        self.runlog.write_text("2026-12-11T00:00:05Z\tjob=critic\tstatus=ok\tproposals=1\tjudged=1\n",
                               encoding="utf-8")
        text, _ = self.build("2026-12-10")
        self.assertIn("Job runs: 1 ok, 0 error", text)
        self.assertIsNone(self.build("2026-12-11")[0])

    def test_verdict_detection_returns_none_without_markers(self):
        self.assertIsNone(mp.count_verdicts("## 2026-12-10 - x\nplain\n", "2026-12-10"))


if __name__ == "__main__":
    unittest.main()
