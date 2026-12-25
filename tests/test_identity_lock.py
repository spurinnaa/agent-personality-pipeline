"""Every writer of the identity file takes the same lock."""
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_quota  # noqa: E402

SCRIPTS = test_quota.SCRIPT.parent
HOLD = """import sys; sys.path.insert(0, sys.argv[1])
from pathlib import Path
from identity_lock import identity_lock
with identity_lock(Path(sys.argv[2])):
    print("held", flush=True); sys.stdin.read()
"""


class LockTests(test_quota.GateRepoCase):
    def start(self, cmd, **env):
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env(**env))

    def hold(self):
        """A separate process that keeps the lock until its stdin closes."""
        holder = subprocess.Popen([sys.executable, "-c", HOLD, str(SCRIPTS), str(self.soul)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        for step in (holder.stdout.close, holder.stdin.close, holder.wait, holder.kill):  # cleanups run last to first
            self.addCleanup(step)
        self.assertEqual(holder.stdout.readline(), "held\n")
        return holder

    def writers(self):
        history = self.dir / "history"
        persona = [sys.executable, str(SCRIPTS / "persona_tools.py"), "--soul", str(self.soul), "--history", str(history)]
        subprocess.run([*persona, "pre"], check=True, capture_output=True)
        self.soul.write_text(self.soul.read_text() + "- second\n")
        self.commit("second", days_ago=20)
        self.git("commit", "-q", "-am", "second state")
        subprocess.run([*persona, "pre"], check=True, capture_output=True)
        return {
            "gate": self.command("autonomy"),
            "persona_tools rollback": [*persona, "rollback"],
            "rollback.sh": ["bash", str(SCRIPTS / "rollback.sh"), "--repo", str(self.repo), "--steps", "1"],
            "diff-cap": [sys.executable, str(SCRIPTS / "diff-cap.py"), "--repo", str(self.repo)],
        }

    def test_two_gates_at_the_same_time_both_land(self):
        running = [self.start(self.command(track)) for track in ("personality", "autonomy")]
        for proc in running:
            _, err = proc.communicate(timeout=60)
            self.assertEqual(proc.returncode, 0, err)
        text = self.soul.read_text()
        self.assertIn("- short", text)
        self.assertIn("- tidy notes alone", text)
        self.assertEqual(self.git("log", "--format=%b").count("track:"), 2)

    def test_every_writer_gives_up_while_the_lock_is_busy(self):
        writers = self.writers()
        before, head = self.soul.read_bytes(), self.git("rev-parse", "HEAD")
        self.hold()
        for name, cmd in writers.items():
            with self.subTest(name):
                proc = self.start(cmd, IDENTITY_LOCK_TIMEOUT="0.3")
                _, err = proc.communicate(timeout=30)
                self.assertNotEqual(proc.returncode, 0)
                self.assertNotIn("Traceback", err)
                self.assertEqual((self.soul.read_bytes(), self.git("rev-parse", "HEAD")), (before, head))

    def test_a_waiting_writer_continues_when_the_lock_is_free(self):
        for name, cmd in self.writers().items():
            with self.subTest(name):
                self.git("checkout", "-q", "--", "SOUL.md")  # drop what the writer before left uncommitted
                holder = self.hold()
                proc = self.start(cmd)
                time.sleep(0.5)
                self.assertIsNone(proc.poll(), "did not wait")
                holder.stdin.close()
                _, err = proc.communicate(timeout=60)
                self.assertEqual(proc.returncode, 0, err)

    def test_a_killed_holder_leaves_no_stale_lock(self):
        holder = self.hold()
        holder.kill()
        holder.wait()
        self.assertEqual(self.gate("autonomy").returncode, 0)
        self.assertEqual(self.git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
