"""Tests for scripts/deploy-cron.sh — path defaults and memory-dir git init.

Two bugs this pins shut:

1. The shipped defaults pointed at ``.hermes/memories/SOUL.md``, which does not
   exist on the reference deployment — the real file is ``~/.hermes/SOUL.md``.
   The autonomy critic log default was ``.json`` while the real file is ``.md``.
2. The jobs were created with no working directory, so bare filenames in the
   prompts resolved against whatever cwd the scheduler happened to use. That is
   how ``personality-proposals.md`` ended up written to the home directory.

The script uses the real `hermes` CLI (not the `cronjob` agent tool), so the test
provides a `hermes` stub on PATH that simulates `cron list`, `cron create`,
`cron edit` against a JSON fixture. The stub's fixture is captured from real
output and kept read-only for job lookup tests.
"""

from __future__ import annotations

import json
import os
import shutil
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


# Real hermes cron list output fixture (captured from live system)
REAL_CRON_LIST_OUTPUT = """┌─────────────────────────────────────────────────────────────────────────┐
│                         Scheduled Jobs                                  │
└─────────────────────────────────────────────────────────────────────────┘

  44d210bf4711 [active]
    Name:      Personality Maturation Review
    Schedule:  0 6 * * 0
    Repeat:    ∞
    Next run:  2026-12-06T06:00:00+00:00
    Deliver:   local
    Workdir:   /home/ubuntu/.hermes
    Last run:  2026-11-30T04:08:47.590526+00:00  ok

  4197e9e710a5 [active]
    Name:      Personality Change Critic
    Schedule:  0 7 * * 0
    Repeat:    ∞
    Next run:  2026-12-06T07:00:00+00:00
    Deliver:   origin
    Workdir:   /home/ubuntu/.hermes
    Last run:  2026-11-29T07:04:19.189667+00:00  ok

  a951d63a775c [active]
    Name:      Autonomy Maturation Review
    Schedule:  0 21 */3 * *
    Repeat:    ∞
    Next run:  2026-12-04T21:00:00+00:00
    Deliver:   local
    Workdir:   /home/ubuntu/.hermes
    Last run:  2026-12-01T21:01:58.543358+00:00  ok

  1464c80053f9 [active]
    Name:      Autonomy Change Critic
    Schedule:  0 22 */3 * *
    Repeat:    ∞
    Next run:  2026-12-04T22:00:00+00:00
    Deliver:   origin
    Workdir:   /home/ubuntu/.hermes
    Last run:  2026-12-01T22:17:56.271028+00:00  ok
"""

# Jobs fixture for the stub (maps job_id -> job data)
JOBS_FIXTURE = {
    "44d210bf4711": {
        "id": "44d210bf4711",
        "name": "Personality Maturation Review",
        "schedule": "0 6 * * 0",
        "deliver": "local",
        "workdir": "/home/ubuntu/.hermes",
    },
    "4197e9e710a5": {
        "id": "4197e9e710a5",
        "name": "Personality Change Critic",
        "schedule": "0 7 * * 0",
        "deliver": "origin",
        "workdir": "/home/ubuntu/.hermes",
    },
    "a951d63a775c": {
        "id": "a951d63a775c",
        "name": "Autonomy Maturation Review",
        "schedule": "0 21 */3 * *",
        "deliver": "local",
        "workdir": "/home/ubuntu/.hermes",
    },
    "1464c80053f9": {
        "id": "1464c80053f9",
        "name": "Autonomy Change Critic",
        "schedule": "0 22 */3 * *",
        "deliver": "origin",
        "workdir": "/home/ubuntu/.hermes",
    },
}


class DeployTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

        self.bin = self.root / "bin"
        self.bin.mkdir()

        # Jobs file for the stub (mutable for create/edit)
        self.jobs_file = self.root / "jobs.json"
        self.jobs_file.write_text(json.dumps(JOBS_FIXTURE, indent=2))

        # Log file to record create/edit calls
        self.log = self.root / "hermes_cron.log"
        self.log.write_text("")

        # hermes stub that simulates cron list/create/edit
        stub = self.bin / "hermes"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, json, os\n"
            f"JOBS_FILE = {repr(str(self.jobs_file))}\n"
            f"LOG_FILE = {repr(str(self.log))}\n"
            "def load_jobs():\n"
            "    with open(JOBS_FILE) as f:\n"
            "        return json.load(f)\n"
            "def save_jobs(jobs):\n"
            "    with open(JOBS_FILE, 'w') as f:\n"
            "        json.dump(jobs, f, indent=2)\n"
            "def log_action(action, **kwargs):\n"
            "    with open(LOG_FILE, 'a') as f:\n"
            "        f.write(json.dumps({'action': action, **kwargs}) + '\\n')\n"
            "def cron_list():\n"
            "    # Return real table output\n"
            "    print(" + repr(REAL_CRON_LIST_OUTPUT) + ")\n"
            "def cron_create():\n"
            "    # Parse args: schedule, prompt, --name, --deliver, --workdir, --skill, --enabled-toolsets\n"
            "    import argparse\n"
            "    parser = argparse.ArgumentParser()\n"
            "    parser.add_argument('schedule')\n"
            "    parser.add_argument('prompt', nargs='?')\n"
            "    parser.add_argument('--name')\n"
            "    parser.add_argument('--deliver')\n"
            "    parser.add_argument('--workdir')\n"
            "    parser.add_argument('--script')\n"
            "    parser.add_argument('--no-agent', action='store_true')\n"
            "    parser.add_argument('--skill', action='append')\n"
            "    parser.add_argument('--enabled-toolsets')\n"
            "    args = parser.parse_args(sys.argv[3:])\n"
            "    jobs = load_jobs()\n"
            "    # Generate new ID\n"
            "    new_id = ''.join([os.urandom(6).hex()])\n"
            "    jobs[new_id] = {\n"
            "        'id': new_id,\n"
            "        'name': args.name,\n"
            "        'schedule': args.schedule,\n"
            "        'deliver': args.deliver,\n"
            "        'workdir': args.workdir,\n"
            "    }\n"
            "    save_jobs(jobs)\n"
            "    log_action('create', job_id=new_id, name=args.name, schedule=args.schedule, deliver=args.deliver, workdir=args.workdir, prompt=args.prompt, script=args.script, no_agent=args.no_agent)\n"
            "    print(f'Created job {new_id}')\n"
            "def cron_edit():\n"
            "    import argparse\n"
            "    parser = argparse.ArgumentParser()\n"
            "    parser.add_argument('job_id')\n"
            "    parser.add_argument('--schedule')\n"
            "    parser.add_argument('--prompt')\n"
            "    parser.add_argument('--deliver')\n"
            "    parser.add_argument('--workdir')\n"
            "    parser.add_argument('--script')\n"
            "    parser.add_argument('--no-agent', action='store_true')\n"
            "    parser.add_argument('--skill', action='append')\n"
            "    parser.add_argument('--clear-skills', action='store_true')\n"
            "    args = parser.parse_args(sys.argv[3:])\n"
            "    jobs = load_jobs()\n"
            "    if args.job_id in jobs:\n"
            "        jobs[args.job_id]['schedule'] = args.schedule\n"
            "        jobs[args.job_id]['deliver'] = args.deliver\n"
            "        jobs[args.job_id]['workdir'] = args.workdir\n"
            "        save_jobs(jobs)\n"
            "        log_action('edit', job_id=args.job_id, name=jobs[args.job_id]['name'], schedule=args.schedule, deliver=args.deliver, workdir=args.workdir, prompt=args.prompt, script=args.script, no_agent=args.no_agent)\n"
            "        print(f'Updated job {args.job_id}')\n"
            "    else:\n"
            "        print(f'Job {args.job_id} not found', file=sys.stderr)\n"
            "        sys.exit(1)\n"
            "if __name__ == '__main__':\n"
            "    if len(sys.argv) < 2:\n"
            "        sys.exit(1)\n"
            "    if sys.argv[1] == 'cron':\n"
            "        if sys.argv[2] == 'list':\n"
            "            cron_list()\n"
            "        elif sys.argv[2] == 'create':\n"
            "            cron_create()\n"
            "        elif sys.argv[2] == 'edit':\n"
            "            cron_edit()\n"
            "        else:\n"
            "            print(f'Unknown cron subcommand: {sys.argv[2]}', file=sys.stderr)\n"
            "            sys.exit(1)\n"
            "    else:\n"
            "        print(f'Unknown command: {sys.argv[1]}', file=sys.stderr)\n"
            "        sys.exit(1)\n",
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
        env["HERMES_HOME"] = str(self.memory)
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

    def invocations(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(ln) for ln in self.log.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def create_calls(self) -> list[dict]:
        return [inv for inv in self.invocations() if inv.get("action") == "create"]

    def edit_calls(self) -> list[dict]:
        return [inv for inv in self.invocations() if inv.get("action") == "edit"]


class DeploysAllFourJobs(DeployTestCase):
    def test_exit_zero(self):
        proc = self.deploy("Lucy")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_every_job_created_or_updated(self):
        self.deploy("Lucy")
        # The 4 LLM jobs of the fixture are updated in place, the 2 gate jobs are new
        self.assertEqual([c["name"] for c in self.create_calls()], ["Personality Apply Gate", "Autonomy Apply Gate"])
        self.assertEqual(len(self.edit_calls()), 4)

    def test_autonomy_jobs_run_daily_behind_the_wake_check(self):
        self.deploy("Lucy")
        for job in self.invocations():
            if job["no_agent"]:
                continue
            daily = job["name"].startswith("Autonomy")
            self.assertEqual(bool(job["script"]), daily, job["name"])
            self.assertNotIn("*/3", job["schedule"])
            if daily:
                self.assertEqual(job["schedule"].split()[2:], ["*", "*", "*"])
                script = self.memory / "scripts" / job["script"]
                proc = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=git_env())
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_schedules_come_from_config(self):
        config = self.root / "config"
        shutil.copytree(REPO_ROOT / "config", config)
        example = config / "cron-schedules.yaml.example"
        example.write_text(example.read_text().replace('"0 7 * * 0"', '"10 8 * * 1"').replace('"5,35 * * * *"', '"7 * * * *"'))
        self.deploy("Lucy", env_overrides={"CONFIG_DIR": str(config)})
        jobs = {job["name"]: job["schedule"] for job in self.invocations()}
        self.assertEqual(jobs["Personality Change Critic"], "10 8 * * 1")
        self.assertEqual(jobs["Autonomy Apply Gate"], "7 * * * *")
        example.write_text("autonomy_review: {}")
        self.assertEqual(self.deploy("Lucy", env_overrides={"CONFIG_DIR": str(config)}).returncode, 2)

    def test_gate_jobs_run_a_script_and_are_the_only_ones_to_notify(self):
        self.deploy("Lucy")
        for job in self.invocations():
            gate = job["name"].endswith("Apply Gate")
            self.assertEqual((job["no_agent"], job["deliver"]), (True, "origin") if gate else (False, "local"), job["name"])
            if gate:
                script = self.memory / "scripts" / job["script"]
                proc = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=git_env())
                self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))  # nothing pending: silent

    def test_every_job_gets_the_memory_dir_as_workdir(self):
        self.deploy("Lucy")
        for inv in self.invocations():
            self.assertIn(str(self.memory), inv.get("workdir", ""))

    def test_prompts_carry_absolute_paths_not_bare_names(self):
        self.deploy("Lucy")
        # Check stdout for identity file paths
        self.assertIn(str(self.memory / "SOUL.md"), self.deploy("Lucy").stdout)
        self.assertNotIn(".hermes/memories/SOUL.md", self.deploy("Lucy").stdout)

    def test_autonomy_log_points_at_the_md_file(self):
        # Check that the prompt template references .md placeholder not .json
        proc = self.deploy("Lucy")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # Check the logged prompt (from invocations log) for the resolved log file path
        job = next(item for item in self.invocations() if item.get("name") == "Autonomy Change Critic")
        deployed_prompt = job.get("prompt", "")
        self.assertIn(f"{self.memory}/autonomy-critic-log.md", deployed_prompt)
        self.assertNotIn("autonomy-critic-log.json", deployed_prompt)
        # Also verify the template file directly
        template = Path(REPO_ROOT) / "prompts" / "autonomy-critic.md"
        content = template.read_text()
        self.assertIn("{AUTONOMY_CRITIC_LOG_FILE}", content)
        self.assertNotIn("autonomy-critic-log.json", content)

    def test_memory_repo_is_initialised(self):
        self.deploy("Lucy")
        self.assertTrue((self.memory / ".git").is_dir())
        self.assertEqual(commit_count(self.memory), 1)

    def test_works_from_an_unrelated_working_directory(self):
        proc = self.deploy("Lucy", cwd=self.root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(len(self.invocations()), 6)


class ExplicitPathsStillWin(DeployTestCase):
    def test_second_argument_overrides_the_identity_file(self):
        custom = self.root / "custom-soul.md"
        custom.write_text("# custom\n", encoding="utf-8")
        proc = self.deploy("Lucy", str(custom))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(str(custom), proc.stdout)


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
        # Check stdout for identity paths (printed by deploy script)
        self.assertIn(f"Identity file: {self.memory}/memories/SOUL.md", proc.stdout)
        self.assertIn(f"User profile: {self.memory}/memories/USER.md", proc.stdout)
        # Also verify prompt templates reference the memories paths
        # The stdout contains the rendered prompt text - check for memories paths
        for name in ("SOUL.md", "USER.md"):
            root = f"{self.memory}/{name}"
            self.assertNotIn(root, proc.stdout, f"prompt points at missing {root}")
            self.assertIn(f"{self.memory}/memories/{name}", proc.stdout)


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


class OnlyFlagAndDryRun(DeployTestCase):
    """Tests for --only flag and --dry-run mode."""

    def test_only_flag_deploys_single_job(self):
        proc = self.deploy("Lucy", "--only", "Personality Change Critic")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # Should only have 1 invocation (edit existing job)
        self.assertEqual(len(self.invocations()), 1)
        self.assertEqual(self.invocations()[0]["name"], "Personality Change Critic")

    def test_only_flag_invalid_job_errors(self):
        proc = self.deploy("Lucy", "--only", "Nonexistent Job")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("unknown job", proc.stderr)

    def test_dry_run_is_read_only(self):
        """--dry-run must never call create or edit."""
        # Reset jobs to empty so we'd create new ones
        self.jobs_file.write_text("{}")
        before = {
            path.name: path.read_bytes() if path.is_file() else None
            for path in self.memory.iterdir()
        }
        proc = self.deploy("Lucy", "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # Zero create/edit calls
        self.assertEqual(len(self.invocations()), 0)
        self.assertIn("[DRY-RUN]", proc.stdout)
        after = {
            path.name: path.read_bytes() if path.is_file() else None
            for path in self.memory.iterdir()
        }
        self.assertEqual(after, before, "dry-run changed the memory directory")
        self.assertFalse((self.memory / ".git").exists(), "dry-run initialized a snapshot repo")

    def test_dry_run_shows_what_would_happen(self):
        proc = self.deploy("Lucy", "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # The 4 known jobs are recognised by name, the 2 gate jobs are new
        self.assertEqual(proc.stdout.count("[DRY-RUN] Would update job"), 4)
        self.assertEqual(proc.stdout.count("and create the job"), 2)


if __name__ == "__main__":
    unittest.main()