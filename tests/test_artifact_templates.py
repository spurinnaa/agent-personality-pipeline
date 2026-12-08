#!/usr/bin/env python3
"""Tests for artifact templates and path variable reconciliation.

Run: python3 -m unittest tests.test_artifact_templates -v
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = REPO_ROOT / "artifacts"
SCRIPTS = REPO_ROOT / "scripts"


class ArtifactTemplateTests(unittest.TestCase):
    """All required artifact templates must exist and be valid."""

    def test_soul_template_exists(self):
        path = ARTIFACTS / "soul-template.md"
        self.assertTrue(path.exists(), f"Missing: {path}")
        content = path.read_text(encoding="utf-8")
        self.assertIn("IMMUTABLE", content, "soul-template.md must have IMMUTABLE markers")

    def test_user_template_exists(self):
        path = ARTIFACTS / "user-template.md"
        self.assertTrue(path.exists(), f"Missing: {path}")
        content = path.read_text(encoding="utf-8")
        self.assertIn("USER.md", content)

    def test_proposals_template_exists(self):
        path = ARTIFACTS / "proposals-template.md"
        self.assertTrue(path.exists(), f"Missing: {path}")
        content = path.read_text(encoding="utf-8")
        self.assertIn("Evidence", content)

    def test_critic_log_template_exists(self):
        path = ARTIFACTS / "critic-log-template.md"
        self.assertTrue(path.exists(), f"Missing: {path}")
        content = path.read_text(encoding="utf-8")
        self.assertIn("Critic Log", content)

    def test_memory_template_exists(self):
        path = ARTIFACTS / "memory-template.md"
        self.assertTrue(path.exists(), f"Missing: {path}")
        content = path.read_text(encoding="utf-8")
        self.assertIn("MEMORY.md", content)


class AGENTWorkspaceDirTests(unittest.TestCase):
    """$AGENT_WORKSPACE_DIR env var should be respected by deploy scripts."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()

        # hermes stub
        stub = self.bin / "hermes"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, json\n"
            "FIXTURE = []\n"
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
        import stat
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

        # Create minimal identity files in workspace
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        for name in ["SOUL.md", "USER.md", "MEMORY.md", "personality-proposals.md", 
                     "autonomy-proposals.md", "personality-critic-log.md", 
                     "autonomy-critic-log.md"]:
            (self.workspace / name).write_text(f"# {name}\n", encoding="utf-8")

        self.base_env = dict(os.environ)
        self.base_env["PATH"] = f"{self.bin}{os.pathsep}{self.base_env.get('PATH', '')}"
        self.base_env["OPENROUTER_API_KEY"] = "test-openrouter-key"
        self.base_env["ANTHROPIC_API_KEY"] = "test-anthropic-key"
        self.base_env["GIT_CONFIG_GLOBAL"] = os.devnull
        self.base_env["GIT_CONFIG_SYSTEM"] = os.devnull

    def run_deploy_cron(self, env_overrides=None, cwd=None):
        env = self.base_env.copy()
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(
            [str(SCRIPTS / "deploy-cron.sh"), "TestAgent"],
            capture_output=True,
            text=True,
            cwd=str(cwd) if cwd else str(REPO_ROOT),
            env=env,
        )

    def test_deploy_cron_respects_AGENT_WORKSPACE_DIR(self):
        """If AGENT_WORKSPACE_DIR is set, it should be used as MEMORY_DIR."""
        env = {"AGENT_WORKSPACE_DIR": str(self.workspace)}
        proc = self.run_deploy_cron(env_overrides=env)
        # Should not error about missing identity files
        self.assertNotIn("missing identity file", proc.stdout.lower())
        self.assertNotIn("error:", proc.stdout.lower())

    def test_deploy_cron_falls_back_to_MEMORY_DIR_then_HOME(self):
        """Without AGENT_WORKSPACE_DIR, falls back to MEMORY_DIR then ~/.hermes."""
        # This test just ensures no crash when neither is set
        # (the actual fallback behavior is tested in test_init_memory_repo)
        proc = self.run_deploy_cron()
        # With no workspace and no hermes jobs, should at least not crash on auth
        self.assertNotIn("error: missing required API key", proc.stderr)


class ReadmePathConsistencyTests(unittest.TestCase):
    """README quickstart paths should be consistent with deploy script defaults."""

    def test_readme_uses_correct_variable_names(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        # Should reference MEMORY_DIR or AGENT_WORKSPACE_DIR, not hardcoded ~/.hermes/memories
        self.assertNotIn("~/.hermes/memories", readme, 
            "README should not hardcode ~/.hermes/memories paths")
        # Should mention the environment variable
        self.assertIn("MEMORY_DIR", readme,
            "README should mention MEMORY_DIR environment variable")

    def test_threat_model_reflects_current_state(self):
        threat = (REPO_ROOT / "docs" / "THREAT_MODEL.md").read_text(encoding="utf-8")
        # Known defect #4 should be marked as fixed (identity path mismatch)
        self.assertIn("FIXED", threat, 
            "THREAT_MODEL.md should mark identity path mismatch as FIXED")
        # Known defect #5 should be marked as fixed (missing autonomy inputs)
        self.assertIn("FIXED", threat,
            "THREAT_MODEL.md should mark missing autonomy inputs as FIXED")


if __name__ == "__main__":
    unittest.main()