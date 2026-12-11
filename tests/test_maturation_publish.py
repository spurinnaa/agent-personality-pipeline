import sys
import tempfile
import unittest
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
### Change 1: first - APPROVED
### Change 2: second - REJECT
## Verdict: IGNORED-ELSEWHERE
"""


class PublishTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.history = self.home / "persona-history"
        self.runlog = self.home / "run.log"

    def tearDown(self):
        self._tmp.cleanup()

    def build(self, date):
        return mp.build_log(date, self.home, self.history, self.runlog, skip_tests=True)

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
        text, _ = self.build("2026-12-11")
        self.assertIn("Job runs: 1 ok, 1 error", text)

    def test_decision_lines_with_change_count(self):
        text = "## 2026-12-10 - Review\n**Decision: APPROVED (2 changes)**\n- **Decision: REJECTED**\n"
        self.assertEqual(mp.count_verdicts(text, "2026-12-10"), (2, 1))

    def test_cycle_window_straddles_midnight(self):
        self.assertTrue(mp.in_window("2026-12-10T23:00:01Z", "2026-12-10"))
        self.assertTrue(mp.in_window("2026-12-11T00:10:00+00:00", "2026-12-10"))
        self.assertFalse(mp.in_window("2026-12-10T11:59:59Z", "2026-12-10"))
        self.assertFalse(mp.in_window("2026-12-11T12:00:00Z", "2026-12-10"))
        self.assertFalse(mp.in_window("garbage", "2026-12-10"))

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
