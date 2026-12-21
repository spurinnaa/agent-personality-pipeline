#!/usr/bin/env python3
"""Tests for deploy-cron.sh prompt rendering — verifies prompts match pipeline config.

Three bugs this pins shut:
1. Config values (max_changes, critic_bias, evidence_threshold, sections) must
   appear EXACTLY in the rendered prompt — no silent mismatches.
2. Changing config MUST change the prompt (deploy reads config at runtime).
3. Broken/missing config MUST make deploy exit 2 with loader error message.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import subprocess

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"
DEPLOY_CRON = SCRIPTS / "deploy-cron.sh"
CONFIG_DIR = REPO_ROOT / "config"


class DeployRenderTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

        self.bin = self.root / "bin"
        self.bin.mkdir()

        # Jobs file for the stub (mutable for create/edit)
        self.jobs_file = self.root / "jobs.json"
        self.jobs_file.write_text("{}")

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
            "    print('[]')\n"
            "def cron_create():\n"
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
        for name in ["SOUL.md", "USER.md", "MEMORY.md"]:
            (self.memory / name).write_text(f"# {name}\n", encoding="utf-8")

    def deploy(self, *args: str, cwd: Path | None = None, env_overrides: dict | None = None):
        env = dict(os.environ)
        env["PATH"] = f"{self.bin}{os.pathsep}{env.get('PATH', '')}"
        env["MEMORY_DIR"] = str(self.memory)
        env["HERMES_HOME"] = str(self.memory)
        env["OPENROUTER_API_KEY"] = "test-openrouter-key"
        env["ANTHROPIC_API_KEY"] = "test-anthropic-key"
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_CONFIG_SYSTEM"] = os.devnull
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

    def get_rendered_prompt(self, job_name: str) -> str:
        """Get the rendered prompt for a specific job from the invocation log (LAST invocation)."""
        last_prompt = ""
        for inv in self.invocations():
            if inv.get("name") == job_name:
                prompt_json = inv.get("prompt", "")
                try:
                    last_prompt = json.loads(prompt_json)
                except json.JSONDecodeError:
                    last_prompt = prompt_json
        return last_prompt

    def setup_temp_config(self, overrides: dict | None = None) -> Path:
        """Copy ALL repo config files (.example -> actual) to temp dir, apply overrides to stability."""
        temp_config = self.root / "config"
        temp_config.mkdir()
        # Copy all .example files as actual names
        for src in CONFIG_DIR.glob("*.example"):
            dst = temp_config / src.stem
            shutil.copy2(src, dst)
        # Apply overrides to stability-limits.yaml
        if overrides:
            import yaml
            stability_path = temp_config / "stability-limits.yaml"
            data = yaml.safe_load(stability_path.read_text(encoding="utf-8"))
            for track, vals in overrides.items():
                if track in data:
                    data[track].update(vals)
            stability_path.write_text(yaml.dump(data, sort_keys=False), encoding="utf-8")
        return temp_config


class ConfigValuesInPromptTests(DeployRenderTestCase):
    """Verify that rendered prompt contains config values exactly."""

    def test_personality_critic_prompt_has_config_values(self):
        proc = self.deploy("Lucy", "--only", "Personality Change Critic")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        prompt = self.get_rendered_prompt("Personality Change Critic")
        self.assertTrue(prompt)
        # From stability-limits.yaml.example
        self.assertIn("Max 2 changes this week", prompt)
        self.assertIn("Bias: reject", prompt)
        self.assertIn("Evidence threshold: repeated", prompt)
        self.assertIn("- Core Personality", prompt)
        self.assertIn("- Language Style", prompt)
        self.assertIn("- Hard Rules", prompt)
        self.assertIn("- Autonomy & Escalation", prompt)

    def test_autonomy_critic_prompt_has_config_values(self):
        proc = self.deploy("Lucy", "--only", "Autonomy Change Critic")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        prompt = self.get_rendered_prompt("Autonomy Change Critic")
        self.assertTrue(prompt)
        # From stability-limits.yaml.example (autonomy track)
        self.assertIn("Max 1 autonomy change this week", prompt)
        self.assertIn("Bias: reject", prompt)
        self.assertIn("Evidence threshold: repeated", prompt)
        # Protected sections from config
        self.assertIn("- Always Ask", prompt)
        self.assertIn("- Hard Rules", prompt)
        self.assertIn("- Critical Response Rules", prompt)
        self.assertIn("- approvals.deny", prompt)
        self.assertIn("- protected paths", prompt)
        # Note: "Autonomy & Escalation" is an EDITABLE section for autonomy, not protected
        # The autonomy-critic.md template only renders PROTECTED_SECTIONS_LIST


class ConfigChangeChangesPromptTests(DeployRenderTestCase):
    """Changing config MUST change the rendered prompt — use temp config with all files."""

    def test_changing_personality_max_changes_changes_prompt(self):
        # First run with repo config (2)
        proc1 = self.deploy("Lucy", "--only", "Personality Change Critic")
        self.assertEqual(proc1.returncode, 0)
        prompt1 = self.get_rendered_prompt("Personality Change Critic")
        self.assertIn("Max 2 changes this week", prompt1)

        # Now run with custom config (5) - copy all config files to temp dir
        temp_config = self.setup_temp_config({"personality": {"max_changes_per_week": 5}})
        proc2 = self.deploy("Lucy", "--only", "Personality Change Critic", env_overrides={"CONFIG_DIR": str(temp_config)})
        self.assertEqual(proc2.returncode, 0, proc2.stdout + proc2.stderr)
        prompt2 = self.get_rendered_prompt("Personality Change Critic")
        self.assertIn("Max 5 changes this week", prompt2)
        self.assertNotIn("Max 2 changes this week", prompt2)


class LineCapTests(DeployRenderTestCase):
    def test_line_caps_come_from_config(self):
        config = self.setup_temp_config({"general": {"max_lines_per_change": 7, "max_lines_per_cycle": 23}})
        for job in ("Personality Maturation Review", "Personality Change Critic", "Autonomy Maturation Review", "Autonomy Change Critic"):
            with self.subTest(job):
                proc = self.deploy("Lucy", "--only", job, env_overrides={"CONFIG_DIR": str(config)})
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                prompt = self.get_rendered_prompt(job)
                self.assertRegex(prompt, r"(?i)max 7 (changed )?lines")
                self.assertNotIn("{MAX_LINES", prompt)
                if "Critic" in job:
                    self.assertIn("23 in the whole patch", prompt)


class BrokenConfigExits2Tests(DeployRenderTestCase):
    """Broken/missing config must make deploy exit 2 with loader error."""

    def _run_broken_config_test(self, stability_content: str, expected_error: str = "failed to load pipeline config"):
        """Helper: write broken stability + valid model-pinning, run --dry-run, assert exit 2."""
        temp_config = self.root / "config"
        temp_config.mkdir()
        (temp_config / "stability-limits.yaml").write_text(stability_content, encoding="utf-8")
        # Copy model-pinning from repo (.example -> actual)
        shutil.copy2(CONFIG_DIR / "model-pinning.yaml.example", temp_config / "model-pinning.yaml")
        proc = self.deploy("Lucy", "--dry-run", env_overrides={"CONFIG_DIR": str(temp_config)})
        self.assertEqual(proc.returncode, 2, f"Expected exit 2, got {proc.returncode}\nstdout: {proc.stdout}\nstderr: {proc.stderr}")
        # Check stderr OR stdout for the error message
        combined = proc.stdout + proc.stderr
        self.assertIn(expected_error, combined, f"Error message '{expected_error}' not found in output: {combined}")

    def test_missing_stability_config_exits_2(self):
        proc = self.deploy("Lucy", "--dry-run", env_overrides={"CONFIG_DIR": "/nonexistent"})
        self.assertEqual(proc.returncode, 2, f"Expected exit 2, got {proc.returncode}\nstdout: {proc.stdout}\nstderr: {proc.stderr}")
        combined = proc.stdout + proc.stderr
        self.assertIn("error: failed to load pipeline config", combined)

    def test_invalid_yaml_in_stability_exits_2(self):
        self._run_broken_config_test("invalid: yaml: [")

    def test_missing_required_key_in_stability_exits_2(self):
        self._run_broken_config_test("personality: {}\nautonomy: {}\ngeneral: {}")

    def test_invalid_critic_bias_exits_2(self):
        self._run_broken_config_test(textwrap.dedent("""
            personality:
              max_changes_per_week: 2
              critic_bias: "super_approve"
              evidence_threshold: "repeated"
              editable_sections: []
              protected_sections: []
            autonomy:
              max_changes_per_week: 1
              critic_bias: "reject"
              evidence_threshold: "repeated"
              editable_sections: []
              protected_sections: []
            general:
              max_lines_per_change: 10
              max_lines_per_cycle: 40
              require_reversibility: true
              require_backup_note: true
              log_rejections: true
              prefer_stability: true
        """).strip())


class ConfigDirCleanlinessTests(DeployRenderTestCase):
    """Ensure deploy-cron.sh doesn't create files in the config directory."""

    def test_no_files_created_in_config_dir_on_deploy(self):
        """After deploy (with hermes STUB), no new files should appear in config dir."""
        # Count files in config dir before
        config_dir = CONFIG_DIR
        before_files = set(config_dir.iterdir()) if config_dir.exists() else set()

        # Run deploy with --dry-run (uses stub hermes)
        proc = self.deploy("Lucy", "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        # Count files in config dir after
        after_files = set(config_dir.iterdir()) if config_dir.exists() else set()

        # No new files should be created
        new_files = after_files - before_files
        self.assertEqual(
            len(new_files), 0,
            f"Deploy created unexpected files in config dir: {[f.name for f in new_files]}"
        )


if __name__ == "__main__":
    unittest.main()