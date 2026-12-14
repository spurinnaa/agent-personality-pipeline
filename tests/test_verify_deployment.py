#!/usr/bin/env python3
"""Tests for verify-deployment.sh and pin-model.sh.

verify-deployment.sh:
- Match -> exit 0
- Model mismatch (including :free suffix) -> exit 1
- Provider mismatch -> exit 1
- Job without model -> exit 1

pin-model.sh:
- Uses STUB cronjob in PATH that logs arguments
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"
VERIFY_SCRIPT = SCRIPTS / "verify-deployment.sh"
PIN_SCRIPT = SCRIPTS / "pin-model.sh"
CONFIG_DIR = REPO_ROOT / "config"


class VerifyDeploymentTests(unittest.TestCase):
    """Test verify-deployment.sh with fixture jobs.json in temp dir."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

        # Create a stub cronjob that logs invocations
        self.bin = self.root / "bin"
        self.bin.mkdir()
        stub = self.bin / "cronjob"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, json, os\n"
            f"LOG_FILE = {repr(str(self.root / 'cronjob.log'))}\n"
            "def log_action(**kwargs):\n"
            "    with open(LOG_FILE, 'a') as f:\n"
            "        f.write(json.dumps(kwargs) + '\\n')\n"
            "if __name__ == '__main__':\n"
            "    if len(sys.argv) >= 2 and sys.argv[1] == 'action=update':\n"
            "        job_id = None\n"
            "        model_json = None\n"
            "        for arg in sys.argv[2:]:\n"
            "            if arg.startswith('job_id='):\n"
            "                job_id = arg[7:]\n"
            "            elif arg.startswith('model='):\n"
            "                model_json = arg[6:]\n"
            "        log_action(action='update', job_id=job_id, model=model_json)\n"
            "        print(f'Updated job {job_id}')\n"
            "    else:\n"
            "        print('stub: unknown args', file=sys.stderr)\n"
            "        sys.exit(1)\n",
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        # Create config dir with model-pinning.yaml
        self.temp_config = self.root / "config"
        self.temp_config.mkdir()
        model_pinning = {
            "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
            "provider": "openrouter",
            "critic_model": "anthropic/claude-sonnet-4",
            "critic_provider": "anthropic",
        }
        import yaml
        (self.temp_config / "model-pinning.yaml").write_text(yaml.dump(model_pinning), encoding="utf-8")

        # Base jobs fixture (all 4 jobs, correctly pinned)
        self.base_jobs = {
            "jobs": [
                {
                    "id": "job1",
                    "name": "Personality Maturation Review",
                    "model": {"model": "nvidia/nemotron-3-ultra-550b-a55b:free", "provider": "openrouter"},
                    "provider": "openrouter",
                    "skills": [],
                    "enabled_toolsets": ["file", "delegation", "terminal", "session_search"],
                    "deliver": "local",
                    "enabled": True,
                },
                {
                    "id": "job2",
                    "name": "Personality Change Critic",
                    "model": {"model": "anthropic/claude-sonnet-4", "provider": "anthropic"},
                    "provider": "anthropic",
                    "skills": [],
                    "enabled_toolsets": ["file", "delegation", "terminal", "session_search"],
                    "deliver": "origin",
                    "enabled": True,
                },
                {
                    "id": "job3",
                    "name": "Autonomy Maturation Review",
                    "model": {"model": "nvidia/nemotron-3-ultra-550b-a55b:free", "provider": "openrouter"},
                    "provider": "openrouter",
                    "skills": [],
                    "enabled_toolsets": ["file", "delegation", "terminal", "session_search"],
                    "deliver": "local",
                    "enabled": True,
                },
                {
                    "id": "job4",
                    "name": "Autonomy Change Critic",
                    "model": {"model": "anthropic/claude-sonnet-4", "provider": "anthropic"},
                    "provider": "anthropic",
                    "skills": [],
                    "enabled_toolsets": ["file", "delegation", "terminal", "session_search"],
                    "deliver": "origin",
                    "enabled": True,
                },
            ]
        }

    def _write_jobs(self, jobs: dict) -> Path:
        jobs_file = self.root / "jobs.json"
        jobs_file.write_text(json.dumps(jobs, indent=2), encoding="utf-8")
        return jobs_file

    def _run_verify(self, jobs: dict, config_dir: Path | None = None) -> subprocess.CompletedProcess:
        jobs_file = self._write_jobs(jobs)
        env = dict(os.environ)
        env["PATH"] = f"{self.bin}{os.pathsep}{env.get('PATH', '')}"
        env["HERMES_JOBS_FILE"] = str(jobs_file)
        env["CONFIG_DIR"] = str(config_dir or self.temp_config)
        return subprocess.run(
            [str(VERIFY_SCRIPT)],
            capture_output=True,
            text=True,
            env=env,
        )

    def test_match_exits_zero(self):
        """All jobs match config -> exit 0."""
        proc = self._run_verify(self.base_jobs)
        self.assertEqual(proc.returncode, 0, f"stdout: {proc.stdout}\nstderr: {proc.stderr}")
        self.assertIn("ALL CHECKS PASSED", proc.stdout)

    def test_model_mismatch_exits_one(self):
        """Model mismatch (different model string) -> exit 1."""
        jobs = json.loads(json.dumps(self.base_jobs))
        jobs["jobs"][0]["model"]["model"] = "different-model"
        proc = self._run_verify(jobs)
        self.assertEqual(proc.returncode, 1, f"stdout: {proc.stdout}\nstderr: {proc.stderr}")
        self.assertIn("MODEL MISMATCH", proc.stdout)

    def test_free_suffix_mismatch_exits_one(self):
        """Only :free suffix difference -> exit 1 (exact string compare)."""
        jobs = json.loads(json.dumps(self.base_jobs))
        # Remove :free suffix from review model
        jobs["jobs"][0]["model"]["model"] = "nvidia/nemotron-3-ultra-550b-a55b"
        proc = self._run_verify(jobs)
        self.assertEqual(proc.returncode, 1, f"stdout: {proc.stdout}\nstderr: {proc.stderr}")
        self.assertIn("MODEL MISMATCH", proc.stdout)

    def test_provider_mismatch_exits_one(self):
        """Provider mismatch -> exit 1."""
        jobs = json.loads(json.dumps(self.base_jobs))
        jobs["jobs"][0]["model"]["provider"] = "anthropic"
        proc = self._run_verify(jobs)
        self.assertEqual(proc.returncode, 1, f"stdout: {proc.stdout}\nstderr: {proc.stderr}")
        self.assertIn("PROVIDER MISMATCH", proc.stdout)

    def test_job_without_model_exits_one(self):
        """Job with null/missing model -> exit 1."""
        jobs = json.loads(json.dumps(self.base_jobs))
        jobs["jobs"][0]["model"] = None
        proc = self._run_verify(jobs)
        self.assertEqual(proc.returncode, 1, f"stdout: {proc.stdout}\nstderr: {proc.stderr}")
        self.assertIn("UNPINNED", proc.stdout)


class PinModelTests(unittest.TestCase):
    """Test pin-model.sh with stub cronjob that logs arguments."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

        # Create a stub cronjob that logs invocations
        self.bin = self.root / "bin"
        self.bin.mkdir()
        stub = self.bin / "cronjob"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, json, os\n"
            f"LOG_FILE = {repr(str(self.root / 'cronjob.log'))}\n"
            "def log_action(**kwargs):\n"
            "    with open(LOG_FILE, 'a') as f:\n"
            "        f.write(json.dumps(kwargs) + '\\n')\n"
            "if __name__ == '__main__':\n"
            "    if len(sys.argv) >= 2 and sys.argv[1] == 'action=update':\n"
            "        job_id = None\n"
            "        model_json = None\n"
            "        for arg in sys.argv[2:]:\n"
            "            if arg.startswith('job_id='):\n"
            "                job_id = arg[7:]\n"
            "            elif arg.startswith('model='):\n"
            "                model_json = arg[6:]\n"
            "        log_action(action='update', job_id=job_id, model=model_json)\n"
            "        print(f'Updated job {job_id}')\n"
            "    else:\n"
            "        print('stub: unknown args', file=sys.stderr)\n"
            "        sys.exit(1)\n",
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        # Create config dir with model-pinning.yaml
        self.temp_config = self.root / "config"
        self.temp_config.mkdir()
        model_pinning = {
            "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
            "provider": "openrouter",
            "critic_model": "anthropic/claude-sonnet-4",
            "critic_provider": "anthropic",
        }
        import yaml
        (self.temp_config / "model-pinning.yaml").write_text(yaml.dump(model_pinning), encoding="utf-8")

        # Base jobs fixture
        self.base_jobs = {
            "jobs": [
                {"id": "job1", "name": "Personality Maturation Review", "model": {}},
                {"id": "job2", "name": "Personality Change Critic", "model": {}},
                {"id": "job3", "name": "Autonomy Maturation Review", "model": {}},
                {"id": "job4", "name": "Autonomy Change Critic", "model": {}},
            ]
        }

    def _write_jobs(self, jobs: dict) -> Path:
        jobs_file = self.root / "jobs.json"
        jobs_file.write_text(json.dumps(jobs, indent=2), encoding="utf-8")
        return jobs_file

    def _run_pin(self, jobs: dict, config_dir: Path | None = None, args: list[str] | None = None) -> subprocess.CompletedProcess:
        jobs_file = self._write_jobs(jobs)
        env = dict(os.environ)
        env["PATH"] = f"{self.bin}{os.pathsep}{env.get('PATH', '')}"
        env["HERMES_JOBS_FILE"] = str(jobs_file)
        env["CONFIG_DIR"] = str(config_dir or self.temp_config)
        cmd = [str(PIN_SCRIPT)]
        if args:
            cmd.extend(args)
        return subprocess.run(cmd, capture_output=True, text=True, env=env)

    def _read_log(self) -> list[dict]:
        log_file = self.root / "cronjob.log"
        if not log_file.exists():
            return []
        return [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def test_without_args_uses_config(self):
        """No args -> pins review jobs with review model, critic jobs with critic model."""
        proc = self._run_pin(self.base_jobs)
        self.assertEqual(proc.returncode, 0, f"stdout: {proc.stdout}\nstderr: {proc.stderr}")
        
        log = self._read_log()
        self.assertEqual(len(log), 4)
        
        # Check review jobs got review model
        for entry in log:
            if entry["job_id"] in ("job1", "job3"):  # Review jobs
                model = json.loads(entry["model"])
                self.assertEqual(model["model"], "nvidia/nemotron-3-ultra-550b-a55b:free")
                self.assertEqual(model["provider"], "openrouter")
            elif entry["job_id"] in ("job2", "job4"):  # Critic jobs
                model = json.loads(entry["model"])
                self.assertEqual(model["model"], "anthropic/claude-sonnet-4")
                self.assertEqual(model["provider"], "anthropic")

    def test_with_args_overrides_config(self):
        """CLI args override config for both review and critic."""
        proc = self._run_pin(
            self.base_jobs,
            args=["openai/gpt-4o", "openai", "openai/gpt-4o-mini", "openai"]
        )
        self.assertEqual(proc.returncode, 0, f"stdout: {proc.stdout}\nstderr: {proc.stderr}")
        
        log = self._read_log()
        self.assertEqual(len(log), 4)
        
        for entry in log:
            if entry["job_id"] in ("job1", "job3"):  # Review jobs
                model = json.loads(entry["model"])
                self.assertEqual(model["model"], "openai/gpt-4o")
                self.assertEqual(model["provider"], "openai")
            elif entry["job_id"] in ("job2", "job4"):  # Critic jobs
                model = json.loads(entry["model"])
                self.assertEqual(model["model"], "openai/gpt-4o-mini")
                self.assertEqual(model["provider"], "openai")


if __name__ == "__main__":
    unittest.main()