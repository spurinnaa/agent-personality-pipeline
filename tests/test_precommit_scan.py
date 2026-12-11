import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import precommit_scan  # noqa: E402


def git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)


class PrecommitScanTest(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory()
        os.chdir(self._tmp.name)
        git("init", "-q")
        git("config", "user.email", "t@example.com")
        git("config", "user.name", "t")
        Path("ok.txt").write_text("hello\n")
        git("add", "ok.txt")
        git("commit", "-q", "-m", "base")

    def tearDown(self):
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def scan(self, *argv):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = precommit_scan.main(list(argv))
        return code, err.getvalue()

    def stage(self, name, content):
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        git("add", name)

    def test_clean_change_passes(self):
        self.stage("doc.md", "plain text\n")
        self.assertEqual(self.scan("--staged")[0], 0)

    def test_key_shapes_are_blocked_without_echoing_them(self):
        secret = "sk-" + "a1" * 12
        self.stage("a.py", f'KEY = "{secret}"\n')
        code, err = self.scan("--staged")
        self.assertEqual(code, 1)
        self.assertIn("a.py:1", err)
        self.assertNotIn(secret, err)

    def test_wallet_address_and_private_key_block_blocked(self):
        self.stage("b.txt", "addr 0x" + "ab" * 20 + "\n" + "-----BEGIN PRIVATE" + " KEY-----\n")
        code, err = self.scan("--staged")
        self.assertEqual(code, 1)
        self.assertIn("hex-address-40", err)
        self.assertIn("private-key-block", err)

    def test_identity_and_memory_paths_blocked(self):
        for name in ("memories/SOUL.md", "SOUL.md", "x/__pycache__/m.pyc", ".env", "state.db", "personality-critic-log.md"):
            with self.subTest(name=name):
                self.stage(name, "x\n")
                code, err = self.scan("--staged")
                self.assertEqual(code, 1, err)
                git("reset", "-q")
                Path(name).unlink()

    def test_template_files_with_similar_names_are_allowed(self):
        self.stage("artifacts/soul-template.md", "# template\n")
        self.stage("tests/fixtures/soul/good.md", "# fixture\n")
        self.assertEqual(self.scan("--staged")[0], 0)

    def test_allow_marker_skips_a_line(self):
        self.stage("fixture.py", 'TOKEN = "sk-' + "b2" * 12 + '"  # scan:allow\n')
        self.assertEqual(self.scan("--staged")[0], 0)

    def test_range_mode_checks_unpushed_commits(self):
        self.stage("c.py", 'K = "sk-' + "c3" * 12 + '"\n')
        git("commit", "-q", "-m", "bad")
        code, err = self.scan("--range", "HEAD~1..HEAD")
        self.assertEqual(code, 1)
        self.assertIn("c.py:1", err)

    def test_bad_range_is_input_error(self):
        self.assertEqual(self.scan("--range", "nope..alsono")[0], 2)


if __name__ == "__main__":
    unittest.main()
