"""Tests for scripts/deploy-cron.sh — path defaults and memory-dir git init.

Two bugs this pins shut:

1. The shipped defaults pointed at ``.hermes/memories/SOUL.md``, which does not
   exist on the reference deployment — the real file is ``~/.hermes/SOUL.md``.
   The autonomy critic log default was ``.json`` while the real file is ``.md``.
2. The jobs were created with no working directory, so bare filenames in the
   prompts resolved against whatever cwd the scheduler happened to use. That is
   how ``personality-proposals.md`` ended up written to the home directory.

``cronjob`` is an agent tool, not a CLI on PATH, so the test puts a recording
stub on PATH and asserts on the arguments the script *would* pass.
"""

from __future__ import annotations

import os
import stat
import tempfile
import textwrap
import unittest
from pathlib import Path

from gitfixtures import (
    DEPLOY_CRON,
    IDENTITY_FILES,
    REPO_ROOT,
    commit_count,
    git_env,
)

import subprocess


class DeployTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "cronjob.log"
        stub = self.bin / "cronjob"
        stub.write_text(
            "#!/usr/bin/env bash\n"
            'args="$*"\n'
            "printf '%s\\n' \"${args//$'\\n'/ }\" >> " + str(self.log) + "\n"
            "exit 0\n",
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        self.memory = self.root / "hermes"
        self.memory.mkdir()
        for name in IDENTITY_FILES:
            (self.memory / name).write_text(f"# {name}\n", encoding="utf-8")

    def deploy(self, *args: str, cwd: Path | None = None, env_overrides: dict | None = None):
        env = git_env()
        env["PATH"] = f"{self.bin}{os.pathsep}{env.get('PATH', '')}"
        env["MEMORY_DIR"] = str(self.memory)
        # Allow test to inject identity paths config
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(
            [str(DEPLOY_CRON), *args],
            capture_output=True,
            text=True,
            cwd=str(cwd) if cwd else str(REPO_ROOT),
            env=env,
        )

    def invocations(self) -> list[str]:
        if not self.log.exists():
            return []
        return [ln for ln in self.log.read_text(encoding="utf-8").splitlines() if ln.strip()]


class DeploysAllFourJobs(DeployTestCase):
    def test_exit_zero(self):
        proc = self.deploy("Lucy")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_four_jobs_created(self):
        self.deploy("Lucy")
        self.assertEqual(len(self.invocations()), 4)

    def test_every_job_gets_the_memory_dir_as_workdir(self):
        self.deploy("Lucy")
        for line in self.invocations():
            self.assertIn(f"workdir={self.memory}", line)

    def test_prompts_carry_absolute_paths_not_bare_names(self):
        self.deploy("Lucy")
        joined = "\n".join(self.invocations())
        self.assertIn(str(self.memory / "SOUL.md"), joined)
        self.assertNotIn(".hermes/memories/SOUL.md", joined)

    def test_autonomy_log_points_at_the_md_file(self):
        self.deploy("Lucy")
        joined = "\n".join(self.invocations())
        self.assertIn("autonomy-critic-log.md", joined)
        self.assertNotIn("autonomy-critic-log.json", joined)

    def test_memory_repo_is_initialised(self):
        self.deploy("Lucy")
        self.assertTrue((self.memory / ".git").is_dir())
        self.assertEqual(commit_count(self.memory), 1)

    def test_works_from_an_unrelated_working_directory(self):
        proc = self.deploy("Lucy", cwd=self.root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(len(self.invocations()), 4)


class ExplicitPathsStillWin(DeployTestCase):
    def test_second_argument_overrides_the_identity_file(self):
        custom = self.root / "custom-soul.md"
        custom.write_text("# custom\n", encoding="utf-8")
        proc = self.deploy("Lucy", str(custom))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(str(custom), "\n".join(self.invocations()))


class FailsLoudlyOnUnsafeMemoryDir(DeployTestCase):
    def test_refuses_when_memory_dir_is_inside_a_tracking_repo(self):
        outer = self.root / "outer"
        outer.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(outer)], check=True, env=git_env())
        subprocess.run(
            ["git", "-C", str(outer), "config", "user.name", "T"], check=True, env=git_env()
        )
        subprocess.run(
            ["git", "-C", str(outer), "config", "user.email", "t@e.com"], check=True, env=git_env()
        )
        (outer / "hermes").mkdir()
        (outer / "hermes" / "SOUL.md").write_text("hi\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(outer), "add", "-A"], check=True, env=git_env())
        subprocess.run(
            ["git", "-C", str(outer), "commit", "-q", "-m", "outer"], check=True, env=git_env()
        )

        env = git_env()
        env["PATH"] = f"{self.bin}{os.pathsep}{env.get('PATH', '')}"
        env["MEMORY_DIR"] = str(outer / "hermes")
        proc = subprocess.run(
            [str(DEPLOY_CRON), "Lucy"],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
            env=env,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.invocations(), [])


class ResolvesIdentityFilesUnderMemories(DeployTestCase):
    """A real deployment keeps the loaded copies in memories/, not at the root.
    
    This is configured via config/identity-paths.yaml with soul_path: "memories/SOUL.md" etc.
    """

    def setUp(self) -> None:
        super().setUp()
        sub = self.memory / "memories"
        sub.mkdir()
        for name in IDENTITY_FILES:
            src = self.memory / name
            if src.exists():
                src.rename(sub / name)
        # Create identity-paths.yaml config in a temp location
        self.identity_config = self.root / "identity-paths.yaml"
        self.identity_config.write_text(textwrap.dedent("""
            soul_path: "memories/SOUL.md"
            user_path: "memories/USER.md"
            memory_path: "memories/MEMORY.md"
            proposals_path: "personality-proposals.md"
            autonomy_proposals_path: "autonomy-proposals.md"
            personality_critic_log: "personality-critic-log.md"
            autonomy_critic_log: "autonomy-critic-log.md"
            baseline_soul_path: "artifacts/soul-template.md"
        """).strip(), encoding="utf-8")

    def test_identity_paths_point_at_memories(self):
        proc = self.deploy("Lucy", env_overrides={"IDENTITY_PATHS_CONFIG": str(self.identity_config)})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(f"Identity file: {self.memory}/memories/SOUL.md", proc.stdout)
        self.assertIn(f"User profile: {self.memory}/memories/USER.md", proc.stdout)

    def test_no_prompt_names_a_nonexistent_identity_file(self):
        proc = self.deploy("Lucy", env_overrides={"IDENTITY_PATHS_CONFIG": str(self.identity_config)})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        joined = "\n".join(self.invocations())
        for name in ("SOUL.md", "USER.md", "MEMORY.md"):
            root = f"{self.memory}/{name}"
            self.assertNotIn(root, joined, f"prompt points at missing {root}")
            self.assertIn(f"{self.memory}/memories/{name}", joined)


class RootCopiesWinWhenBothExist(DeployTestCase):
    def test_root_copy_is_preferred(self):
        sub = self.memory / "memories"
        sub.mkdir()
        for name in IDENTITY_FILES:
            (sub / name).write_text("# stale\n", encoding="utf-8")
        proc = self.deploy("Lucy")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        identity_line = next(
            ln for ln in proc.stdout.splitlines() if ln.startswith("Identity file:")
        )
        self.assertIn(f"Identity file: {self.memory}/SOUL.md", identity_line)


if __name__ == "__main__":
    unittest.main()
