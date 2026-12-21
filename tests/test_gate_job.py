"""gate-job.py: only a committed change may reach the chat."""
import json
import os
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_quota  # noqa: E402
from test_apply_gate import CONFIG, approve, entry  # noqa: E402

JOB = Path(test_quota.SCRIPT).with_name("gate-job.py")


def day(ago=0):
    return (datetime.now(timezone.utc) - timedelta(days=ago)).strftime("%Y-%m-%d")


class GateJobTests(test_quota.GateRepoCase):
    def setUp(self):
        super().setUp()
        self.pending = self.dir / "pending"
        self.pending.mkdir()

    def critic(self, verdicts, date=None, age=3600, patch=True, inside=None):
        """Leave the files a critic run leaves behind."""
        date = date or day()
        approved = any(v["verdict"] == "APPROVE" for v in verdicts)
        (self.dir / "proposals.md").write_text(entry(day=date), encoding="utf-8")
        files = [self.pending / f"autonomy-{date}.verdict.json"]
        files[0].write_text(json.dumps({"track": "autonomy", "date": inside or date, "critic_model": "m", "verdicts": verdicts,
                                        "patch_file": f"autonomy-{date}.patch" if approved else None}))
        if approved and patch:
            files.append(self.pending / f"autonomy-{date}.patch")
            files[1].write_text(test_quota.PATCHES["autonomy"][1])
        for f in files:
            os.utime(f, (f.stat().st_mtime - age,) * 2)

    def job(self, config=CONFIG):
        r = subprocess.run([sys.executable, str(JOB), "--track", "autonomy", "--pending", str(self.pending), "--identity",
                            str(self.soul), "--proposals", str(self.dir / "proposals.md"), "--config", str(config),
                            "--log", str(self.dir / "gate.log"), "--baseline", str(self.dir / "none.json")],
                           capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(self.dir)})
        self.assertEqual(r.returncode, 0, r.stderr)
        log = self.dir / "gate.log"
        return r.stdout, [json.loads(x)["result"] for x in log.read_text().splitlines()] if log.exists() else []

    def test_message_after_a_commit_shows_the_committed_lines(self):
        for ago in (0, 1):
            with self.subTest(ago):
                self.setUp()
                self.critic(approve("Autonomy & Escalation"), date=day(ago))
                out, log = self.job()
                self.assertIn("Autonomy change applied (" + self.git("rev-parse", "--short=8", "HEAD").strip(), out)
                self.assertIn("+- tidy notes alone", out)
                self.assertEqual(log, ["applied"])
                self.assertEqual(self.job(), ("", ["applied"]))  # once only

    def test_approved_but_rejected_is_logged_and_not_sent(self):
        for name, kw in {
            "section outside the track": dict(verdicts=approve("Hard Rules"), patch=False),
            "old verdict": dict(verdicts=approve("Autonomy & Escalation"), date=day(3)),
            "old verdict under a new name": dict(verdicts=approve("Autonomy & Escalation"), inside=day(1)),
        }.items():
            with self.subTest(name):
                self.setUp()
                self.critic(**kw)
                self.assertEqual(self.job(), ("", ["rejected"]))
                self.assertEqual(self.soul.read_text(), test_quota.SOUL)
                self.assertEqual(list(self.pending.glob("*.json")), [])

    def test_silent_when_there_is_nothing_to_do(self):
        self.assertEqual(self.job(), ("", []))
        self.critic(approve("Autonomy & Escalation"), age=60)  # the critic may still be writing
        self.assertEqual(self.job(), ("", []))
        self.critic([{**approve("Autonomy & Escalation")[0], "verdict": "REJECT"}])
        (self.pending / f"autonomy-{day()}.patch").unlink()
        self.assertEqual(self.job(), ("", ["nothing"]))

    def test_a_broken_gate_is_reported(self):
        self.critic(approve("Autonomy & Escalation"))
        out, log = self.job(config=self.dir / "no-config")
        self.assertEqual(log, ["broken"])
        self.assertIn("Apply gate failed", out)


if __name__ == "__main__":
    unittest.main()
