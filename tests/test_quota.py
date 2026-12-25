"""The weekly change quota: counted by the gate from the memory repo's history."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_apply_gate import CONFIG, HERMES_TOOLS, SCRIPT, approve, diff, entry  # noqa: E402
import json  # noqa: E402

SOUL = "# Lucy\n\n## Core Personality\n- warm\n\n## Autonomy & Escalation\n- ask first\n\n## Hard Rules\n- no money\n"
PATCHES = {
    "personality": ("Core Personality", diff("S", 3, 2, 3, 3, ["## Core Personality", "- warm"], ["- short"])),
    "autonomy": ("Autonomy & Escalation", diff("S", 6, 2, 6, 3, ["## Autonomy & Escalation", "- ask first"], ["- tidy notes alone"])),
}


class GateRepoCase(unittest.TestCase):
    """A memory repo with a 30 days old baseline; the gate runs for real against it."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "hermes_tools.py").write_text(HERMES_TOOLS, encoding="utf-8")
        (self.dir / "proposals.md").write_text(entry(), encoding="utf-8")
        self.repo = self.dir / "memory"
        self.repo.mkdir()
        self.soul = self.repo / "SOUL.md"
        self.soul.write_text(SOUL, encoding="utf-8")
        self.git("init", "-q")
        self.git("add", "SOUL.md")
        self.commit("baseline", days_ago=30)

    def git(self, *args, **env):
        cmd = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@localhost", *args]
        return subprocess.run(cmd, capture_output=True, text=True, check=True, env={**os.environ, **env}).stdout

    def commit(self, message, days_ago):
        stamp = f"{int(time.time() - days_ago * 86400)} +0000"
        self.git("commit", "-q", "--allow-empty", "-m", message, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)

    def command(self, track, approved=1, date="2026-12-16"):
        section, patch = PATCHES[track]
        verdicts = [approve(section, f"P{i}")[0] for i in range(approved)]
        (self.dir / f"{track}.json").write_text(json.dumps({"track": track, "date": date, "critic_model": "m",
                                                     "patch_file": f"{track}-{date}.patch", "verdicts": verdicts}))
        (self.dir / f"{track}.patch").write_text(patch)
        return [
             sys.executable, str(SCRIPT), "--verdict", str(self.dir / f"{track}.json"), "--patch", str(self.dir / f"{track}.patch"),
             "--identity", str(self.soul), "--config", str(CONFIG), "--track", track, "--out", str(self.dir / "out"),
             "--proposals", str(self.dir / "proposals.md"), "--baseline", str(self.dir / "none.json"), "--apply"]

    def env(self, **more):
        return {**os.environ, "PYTHONPATH": str(self.dir), **more}

    def gate(self, *args, **kw):
        return subprocess.run(self.command(*args, **kw), capture_output=True, text=True, env=self.env())


class QuotaTests(GateRepoCase):
    def rejected(self, proc):
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("REJECT: quota", proc.stderr)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_an_applied_change_is_committed_and_tagged(self):
        proc = self.gate("autonomy")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("- tidy notes alone", self.soul.read_text())
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertIn("track:autonomy\nchanges:1\nverdict:2026-12-16", self.git("log", "-1", "--format=%B"))

    def test_second_autonomy_change_in_a_week_is_rejected(self):
        self.assertEqual(self.gate("autonomy").returncode, 0)
        before = self.soul.read_bytes()
        self.rejected(self.gate("autonomy"))
        self.assertEqual(self.soul.read_bytes(), before)
        self.assertEqual(self.gate("personality").returncode, 0)  # the other track has its own quota

    def test_window_is_seven_days(self):
        self.commit("x\n\ntrack:autonomy\nchanges:1", days_ago=7.1)
        self.commit("only talks about track:autonomy here", days_ago=1)
        self.assertEqual(self.gate("autonomy").returncode, 0)
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.commit("x\n\ntrack:autonomy", days_ago=6.9)  # no count: one change
        self.rejected(self.gate("autonomy"))

    def test_changes_are_counted_not_commits(self):
        self.rejected(self.gate("personality", approved=3))
        self.assertEqual(self.gate("personality", approved=2).returncode, 0)
        self.assertIn("changes:2", self.git("log", "-1", "--format=%B"))
        self.rejected(self.gate("personality"))

    def test_without_history_nothing_is_applied(self):
        subprocess.run(["rm", "-rf", str(self.repo / ".git")], check=True)
        proc = self.gate("autonomy")
        self.assertIn("REJECT: quota", proc.stderr)
        self.assertEqual(self.soul.read_text(), SOUL)

    def test_earlier_edits_get_their_own_commit(self):
        self.soul.write_text(SOUL.replace("- no money", "- no money, ever"))
        self.assertEqual(self.gate("autonomy").returncode, 0)
        self.assertNotIn("ever", self.git("show", "-U0", "--format=", "HEAD"))
        self.assertIn("ever", self.git("show", "HEAD~1"))

    def test_a_failed_commit_undoes_the_change(self):
        (self.repo / ".git" / "index.lock").write_text("")
        proc = self.gate("autonomy")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("change undone", proc.stderr)
        self.assertEqual(self.soul.read_text(), SOUL)


if __name__ == "__main__":
    unittest.main()
