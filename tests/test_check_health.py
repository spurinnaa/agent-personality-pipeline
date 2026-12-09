#!/usr/bin/env python3
"""Tests for scripts/check-health.sh — health checks for cron jobs.

The script checks:
1. Review/critic jobs haven't exceeded max days since last run
2. Jobs aren't failing due to model/provider errors
3. API keys are present for configured providers

Run: python3 -m unittest tests.test_check_health -v
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
import textwrap
import unittest
from pathlib import Path

import subprocess

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"
CHECK_HEALTH = SCRIPTS / "check-health.sh"


# Real hermes cron list JSON output fixture (captured from live system)
REAL_CRON_LIST_JSON = [
    {
        "id": "44d210bf4711",
        "name": "Personality Maturation Review",
        "schedule": "0 6 * * 0",
        "deliver": "local",
        "workdir": "/home/ubuntu/.hermes",
        "last_run": "2026-12-01T06:00:00+00:00",
        "status": "ok",
        "model": {"model": "nvidia/nemotron-3-ultra-550b-a55b:free", "provider": "openrouter"}
    },
    {
        "id": "4197e9e710a5",
        "name": "Personality Change Critic",
        "schedule": "0 7 * * 0",
        "deliver": "origin",
        "workdir": "/home/ubuntu/.hermes",
        "last_run": "2026-12-01T07:00:00+00:00",
        "status": "ok",
        "model": {"model": "anthropic/claude-sonnet-4", "provider": "anthropic"}
    },
    {
        "id": "a951d63a775c",
        "name": "Autonomy Maturation Review",
        "schedule": "0 21 */3 * *",
        "deliver": "local",
        "workdir": "/home/ubuntu/.hermes",
        "last_run": "2026-12-04T21:00:00+00:00",
        "status": "ok",
        "model": {"model": "nvidia/nemotron-3-ultra-550b-a55b:free", "provider": "openrouter"}
    },
    {
        "id": "1464c80053f9",
        "name": "Autonomy Change Critic",
        "schedule": "0 22 */3 * *",
        "deliver": "origin",
        "workdir": "/home/ubuntu/.hermes",
        "last_run": "2026-12-04T22:00:00+00:00",
        "status": "ok",
        "model": {"model": "anthropic/claude-sonnet-4", "provider": "anthropic"}
    }
]


class CheckHealthTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()

        # hermes stub that simulates cron list --json
        stub = self.bin / "hermes"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, json, os\n"
            f"FIXTURE = {REAL_CRON_LIST_JSON}\n"
            "def cron_list():\n"
            "    print(json.dumps(FIXTURE))\n"
            "if __name__ == '__main__':\n"
            "    if len(sys.argv) >= 3 and sys.argv[1] == 'cron' and sys.argv[2] == 'list':\n"
            "        if '--json' in sys.argv:\n"
            "            cron_list()\n"
            "        else:\n"
            "            print('table output not supported in stub')\n"
            "    else:\n"
            "        print(f'Unknown command: {sys.argv[1:]}', file=sys.stderr)\n"
            "        sys.exit(1)\n",
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        # Default env with API keys
        self.base_env = dict(os.environ)
        self.base_env["PATH"] = f"{self.bin}{os.pathsep}{self.base_env.get('PATH', '')}"
        self.base_env["OPENROUTER_API_KEY"] = "test-openrouter-key"
        self.base_env["ANTHROPIC_API_KEY"] = "test-anthropic-key"
        self.base_env["GIT_CONFIG_GLOBAL"] = os.devnull
        self.base_env["GIT_CONFIG_SYSTEM"] = os.devnull

    def run_check_health(self, *args, env_overrides=None, cwd=None):
        env = self.base_env.copy()
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(
            [str(CHECK_HEALTH), *args],
            capture_output=True,
            text=True,
            cwd=str(cwd) if cwd else str(REPO_ROOT),
            env=env,
        )


class HealthyPipelineTests(CheckHealthTestCase):
    """Pipeline with recent runs and valid API keys should pass."""

    def test_exit_zero_on_healthy(self):
        proc = self.run_check_health()
        self.assertEqual(proc.returncode, 0, f"stdout: {proc.stdout}\nstderr: {proc.stderr}")

    def test_reports_all_jobs_ok(self):
        proc = self.run_check_health()
        self.assertIn("Personality Maturation Review", proc.stdout)
        self.assertIn("Personality Change Critic", proc.stdout)
        self.assertIn("Autonomy Maturation Review", proc.stdout)
        self.assertIn("Autonomy Change Critic", proc.stdout)
        self.assertIn("OK", proc.stdout)

    def test_missing_pipeline_job_fails_health_check(self):
        fixture = json.dumps(REAL_CRON_LIST_JSON[:-1])
        stub = self.bin / "hermes"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            f"print({fixture!r})\n",
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        proc = self.run_check_health()

        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("MISSING JOB: Autonomy Change Critic", proc.stdout)


class UnsafeConfigTests(CheckHealthTestCase):
    def test_shell_syntax_in_config_is_rejected_without_execution(self):
        marker = self.root / "injected"
        config = self.root / "health-check.yaml"
        config.write_text(
            textwrap.dedent(
                f"""\
                thresholds:
                  personality_review_days: "8; touch {marker}"
                """
            ),
            encoding="utf-8",
        )

        proc = self.run_check_health("--config", str(config))

        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertFalse(marker.exists(), "config text was executed as shell code")


class StaleJobTests(CheckHealthTestCase):
    """Jobs that haven't run within threshold should warn."""

    def make_stale_fixture(self, days_ago):
        """Create a fixture with last_run N days ago (returns Python list)."""
        from datetime import datetime, timedelta, timezone
        stale_date = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
        fixture = [dict(job) for job in REAL_CRON_LIST_JSON]  # deep copy
        for job in fixture:
            job["last_run"] = stale_date
        return fixture  # return Python list, not JSON string

    def test_warns_when_personality_review_stale(self):
        """Personality review weekly - warn after 8 days."""
        stale_fixture = self.make_stale_fixture(9)  # 9 days ago > 8 day threshold
        stale_json = json.dumps(stale_fixture)
        stub = self.bin / "hermes"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, json\n"
            f"FIXTURE = {repr(stale_json)}\n"
            "if len(sys.argv) >= 3 and sys.argv[1] == 'cron' and sys.argv[2] == 'list' and '--json' in sys.argv:\n"
            "    print(FIXTURE)\n",
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        proc = self.run_check_health()
        self.assertNotEqual(proc.returncode, 0, "Should fail on stale job")
        self.assertIn("STALE", proc.stdout)
        self.assertIn("Personality Maturation Review", proc.stdout)

    def test_warns_when_autonomy_review_stale(self):
        """Autonomy review every 3 days - warn after 4 days."""
        stale_fixture = self.make_stale_fixture(5)  # 5 days ago > 4 day threshold
        stale_json = json.dumps(stale_fixture)
        stub = self.bin / "hermes"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, json\n"
            f"FIXTURE = {repr(stale_json)}\n"
            "if len(sys.argv) >= 3 and sys.argv[1] == 'cron' and sys.argv[2] == 'list' and '--json' in sys.argv:\n"
            "    print(FIXTURE)\n",
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        proc = self.run_check_health()
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("STALE", proc.stdout)
        self.assertIn("Autonomy Maturation Review", proc.stdout)

    def test_ok_when_within_threshold(self):
        """Jobs within threshold should pass."""
        # 7 days ago for weekly (threshold 8) = OK
        # 3 days ago for 3-day (threshold 4) = OK
        from datetime import datetime, timedelta, timezone
        recent_date = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        fixture = [dict(job) for job in REAL_CRON_LIST_JSON]  # deep copy
        for job in fixture:
            job["last_run"] = recent_date
        fresh_json = json.dumps(fixture)
        stub = self.bin / "hermes"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, json\n"
            f"FIXTURE = {repr(fresh_json)}\n"
            "if len(sys.argv) >= 3 and sys.argv[1] == 'cron' and sys.argv[2] == 'list' and '--json' in sys.argv:\n"
            "    print(FIXTURE)\n",
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        proc = self.run_check_health()
        self.assertEqual(proc.returncode, 0, f"stdout: {proc.stdout}\nstderr: {proc.stderr}")


class ModelErrorTests(CheckHealthTestCase):
    """Jobs failing due to model/provider errors should be detected."""

    def test_detects_model_error_status(self):
        fixture = [dict(job) for job in REAL_CRON_LIST_JSON]  # deep copy
        fixture[0]["status"] = "error"
        fixture[0]["last_error"] = "model not found: invalid-model"
        error_json = json.dumps(fixture)
        fixture_file = self.root / "error_fixture.json"
        fixture_file.write_text(error_json)
        stub = self.bin / "hermes"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, json\n"
            f"FIXTURE_PATH = {repr(str(fixture_file))}\n"
            "if len(sys.argv) >= 3 and sys.argv[1] == 'cron' and sys.argv[2] == 'list' and '--json' in sys.argv:\n"
            "    with open(FIXTURE_PATH) as f:\n"
            "        sys.stdout.write(f.read())\n",
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        proc = self.run_check_health()
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("MODEL ERROR", proc.stdout)
        self.assertIn("Personality Maturation Review", proc.stdout)


class AuthCheckTests(CheckHealthTestCase):
    """Missing API keys for configured providers should fail."""

    def test_fails_when_openrouter_key_missing(self):
        proc = self.run_check_health(env_overrides={"OPENROUTER_API_KEY": ""})
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("MISSING API KEY", proc.stdout)
        self.assertIn("OPENROUTER_API_KEY", proc.stdout)

    def test_fails_when_anthropic_key_missing(self):
        proc = self.run_check_health(env_overrides={"ANTHROPIC_API_KEY": ""})
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("MISSING API KEY", proc.stdout)
        self.assertIn("ANTHROPIC_API_KEY", proc.stdout)

    def test_passes_when_both_keys_present(self):
        proc = self.run_check_health()
        self.assertEqual(proc.returncode, 0, f"stdout: {proc.stdout}\nstderr: {proc.stderr}")


class ConfigThresholdTests(CheckHealthTestCase):
    """Custom thresholds from config file should be respected."""

    def test_uses_custom_threshold_from_config(self):
        # Create config with custom threshold
        config = self.root / "health-check.yaml"
        config.write_text(textwrap.dedent("""
            thresholds:
              personality_review_days: 14
              personality_critic_days: 14
              autonomy_review_days: 7
              autonomy_critic_days: 7
        """).strip())

        # 10 days ago - would fail with default 8, but pass with custom 14
        from datetime import datetime, timedelta, timezone
        stale_date = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        recent_date = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        fixture = [dict(job) for job in REAL_CRON_LIST_JSON]  # deep copy
        for job in fixture:
            job["last_run"] = recent_date if job["name"].startswith("Autonomy") else stale_date

        stub = self.bin / "hermes"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, json\n"
            f"FIXTURE = {repr(json.dumps(fixture))}\n"
            "if len(sys.argv) >= 3 and sys.argv[1] == 'cron' and sys.argv[2] == 'list' and '--json' in sys.argv:\n"
            "    print(FIXTURE)\n",
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        proc = self.run_check_health("--config", str(config))
        self.assertEqual(proc.returncode, 0, f"Should pass with custom threshold\nstdout: {proc.stdout}")


if __name__ == "__main__":
    unittest.main()
