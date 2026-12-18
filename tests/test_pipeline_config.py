#!/usr/bin/env python3
"""Tests for scripts/pipeline_config.py — config loader with schema validation."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "pipeline_config.py"


def run_script(*args: str, cwd: Path | None = None, env: dict | None = None) -> tuple[int, str, str]:
    """Run the pipeline_config script and return (exit_code, stdout, stderr)."""
    import subprocess
    import os
    import sys

    cmd = [sys.executable, str(SCRIPT), *args]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else str(REPO_ROOT),
        env=env or os.environ.copy(),
    )
    return proc.returncode, proc.stdout, proc.stderr


class PipelineConfigTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmpdir = Path(self._tmp.name)

    def write_config(self, name: str, content: str) -> Path:
        path = self.tmpdir / name
        path.write_text(content, encoding="utf-8")
        return path


class ValidConfigTests(PipelineConfigTestCase):
    """Tests that valid configs pass."""

    def test_valid_stability_limits_example(self):
        """The repo's stability-limits.yaml.example should be valid."""
        code, out, err = run_script("--config-dir", str(REPO_ROOT / "config"))
        self.assertEqual(code, 0, f"stdout: {out}\nstderr: {err}")
        self.assertIn("personality", out)
        self.assertIn("autonomy", out)

    def test_valid_model_pinning_example(self):
        """The repo's model-pinning.yaml.example should be valid."""
        code, out, err = run_script("--config-dir", str(REPO_ROOT / "config"))
        self.assertEqual(code, 0, f"stdout: {out}\nstderr: {err}")
        self.assertIn("model=", out)
        self.assertIn("critic_model=", out)

    def test_valid_minimal_stability_limits(self):
        """A minimal but complete stability-limits.yaml passes."""
        stability = """
personality:
  max_changes_per_week: 2
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"]
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 0, f"stdout: {out}\nstderr: {err}")

    def test_json_output_valid(self):
        """--json outputs valid JSON for valid config."""
        code, out, err = run_script("--config-dir", str(REPO_ROOT / "config"), "--json")
        self.assertEqual(code, 0, f"stdout: {out}\nstderr: {err}")
        data = json.loads(out)
        self.assertIn("stability_limits", data)
        self.assertIn("model_pinning", data)
        self.assertNotIn("_meta", data)


class MissingKeyTests(PipelineConfigTestCase):
    """Tests that missing keys exit with code 2."""

    def test_missing_personality_section(self):
        stability = """
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("missing section 'personality'", err)

    def test_missing_max_changes_per_week(self):
        stability = """
personality:
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"]
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("missing key 'max_changes_per_week'", err)

    def test_missing_model_key(self):
        stability = """
personality:
  max_changes_per_week: 2
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"]
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("missing key 'model'", err)


class WrongTypeTests(PipelineConfigTestCase):
    """Tests that wrong types exit with code 2."""

    def test_max_changes_per_week_as_string(self):
        stability = """
personality:
  max_changes_per_week: "two"
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"]
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("wrong type", err)
        self.assertIn("int", err)

    def test_editable_sections_as_string(self):
        stability = """
personality:
  max_changes_per_week: 2
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: "Core Personality"
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("wrong type", err)
        self.assertIn("list", err)

    def test_require_reversibility_as_string(self):
        stability = """
personality:
  max_changes_per_week: 2
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"]
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: "yes"
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("wrong type", err)
        self.assertIn("bool", err)


class UnknownFileTests(PipelineConfigTestCase):
    """Tests that missing/unknown config files exit with code 2."""

    def test_missing_stability_limits_file(self):
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("not found", err)

    def test_missing_model_pinning_file(self):
        stability = """
personality:
  max_changes_per_week: 2
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"]
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        self.write_config("stability-limits.yaml", stability)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("not found", err)

    def test_both_files_missing(self):
        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("not found", err)

    def test_fallback_to_example_files(self):
        """If main files don't exist, .example files are used."""
        # Create only .example files
        stability = """
personality:
  max_changes_per_week: 2
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"]
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml.example", stability)
        self.write_config("model-pinning.yaml.example", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 0, f"stdout: {out}\nstderr: {err}")
        self.assertIn(".example", out)


class InvalidYamlTests(PipelineConfigTestCase):
    """Tests that invalid YAML exits with code 2."""

    def test_invalid_yaml_syntax(self):
        stability = """
personality:
  max_changes_per_week: 2
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("YAML parse error", err)


class EnumValidationTests(PipelineConfigTestCase):
    """Tests that enum values are validated."""

    def test_invalid_critic_bias(self):
        stability = """
personality:
  max_changes_per_week: 2
  critic_bias: "invalid"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"]
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("critic_bias", err)

    def test_autonomy_must_be_reject_bias(self):
        stability = """
personality:
  max_changes_per_week: 2
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"]
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "neutral"
  evidence_threshold: "repeated"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("autonomy.critic_bias MUST be 'reject'", err)

    def test_autonomy_evidence_must_be_repeated_or_strong(self):
        stability = """
personality:
  max_changes_per_week: 2
  critic_bias: "reject"
  evidence_threshold: "repeated"
  editable_sections: ["Core Personality"]
  protected_sections: ["Hard Rules"]
autonomy:
  max_changes_per_week: 1
  critic_bias: "reject"
  evidence_threshold: "single"
  editable_sections: ["Autonomy & Escalation"]
  protected_sections: ["Always Ask"]
general:
  max_lines_per_change: 10
  max_lines_per_cycle: 40
  require_reversibility: true
  require_backup_note: true
  log_rejections: true
  prefer_stability: true
"""
        model = """
model: "test/model"
provider: "test"
critic_model: "test/critic"
critic_provider: "test"
"""
        self.write_config("stability-limits.yaml", stability)
        self.write_config("model-pinning.yaml", model)

        code, out, err = run_script("--config-dir", str(self.tmpdir))
        self.assertEqual(code, 2, f"Expected exit 2, got {code}\nstdout: {out}\nstderr: {err}")
        self.assertIn("autonomy.evidence_threshold MUST be 'repeated' or 'strong'", err)


class ImportableTests(PipelineConfigTestCase):
    """Tests that the module is importable."""

    def test_importable(self):
        """from pipeline_config import load_config should work."""
        import sys
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        from pipeline_config import load_config, validate_schema, load_yaml
        self.assertTrue(callable(load_config))
        self.assertTrue(callable(validate_schema))
        self.assertTrue(callable(load_yaml))


if __name__ == "__main__":
    unittest.main()