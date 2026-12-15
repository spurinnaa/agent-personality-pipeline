#!/usr/bin/env python3
"""Day 4 contract: the critic writes a patch + verdict JSON to pending/ and never edits identity files."""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "tests"))

from maturation_publish import count_verdicts  # noqa: E402
from test_deploy_render import DeployRenderTestCase  # noqa: E402

try:
    import jsonschema
except ImportError:  # pragma: no cover - the VPS has it; skip rather than pass silently
    jsonschema = None

SCHEMA = json.loads((REPO / "artifacts" / "verdict-schema.json").read_text(encoding="utf-8"))
RULES = ["Evidence Standards", "Anti-Sycophancy", "Change Quality", "Stability Rules", "Protected Sections"]
TRACKS = {"personality": REPO / "prompts" / "personality-critic.md", "autonomy": REPO / "prompts" / "autonomy-critic.md"}


class PromptContractTests(unittest.TestCase):
    def test_both_prompts_follow_the_output_contract(self):
        rule_enum = SCHEMA["properties"]["verdicts"]["items"]["properties"]["rule"]["enum"]
        self.assertEqual(rule_enum, RULES)
        for track, path in TRACKS.items():
            text = path.read_text(encoding="utf-8")
            with self.subTest(track=track):
                # never applies changes or writes notes about them
                self.assertNotRegex(text, r"Apply to `\{IDENTITY_FILE\}`")
                self.assertNotIn("write backup note", text)
                for ph in ("{IDENTITY_FILE}", "{USER_PROFILE_FILE}", "{MEMORY_FILE}"):
                    self.assertRegex(text, r"Do NOT edit[^\n]*" + re.escape(ph))
                # always a verdict file, a patch only when something is approved
                for needle in (f"ALWAYS write `{{PENDING_DIR}}/{track}-<date>.verdict.json`", "{VERDICT_SCHEMA_FILE}",
                               f"ONLY if at least one proposal is APPROVED: write `{{PENDING_DIR}}/{track}-<date>.patch`",
                               "respond exactly `[SILENT]`, whatever the verdicts",
                               "`VERDICT: APPROVE proposal_id=<id> rule=<rule>`", "`VERDICT: REJECT proposal_id=<id> rule=<rule>`",
                               "Rule Applied: [" + " / ".join(RULES) + "]"):
                    self.assertIn(needle, text)
                self.assertNotIn("update: [what changed]", text)


def verdict(pid: str, v: str, rule: str = "Evidence Standards") -> dict:
    return {"proposal_id": pid, "verdict": v, "rule": rule, "section": "Language Style", "reason": "Repeated request in 3 sessions."}


def doc(verdicts: list, patch: str | None, **over) -> dict:
    d = {"track": "personality", "date": "2026-12-15", "critic_model": "test/model", "patch_file": patch, "verdicts": verdicts}
    d.update(over)
    return d


@unittest.skipIf(jsonschema is None, "jsonschema not installed")
class VerdictSchemaTests(unittest.TestCase):
    def valid(self, d: dict) -> bool:
        return not list(jsonschema.Draft202012Validator(SCHEMA).iter_errors(d))

    def test_schema_itself_is_valid(self):
        jsonschema.Draft202012Validator.check_schema(SCHEMA)

    def test_accepted_documents(self):
        cases = {
            "no proposals": doc([], None),
            "all rejected": doc([verdict("P1", "REJECT", "Anti-Sycophancy"), verdict("P2", "REJECT")], None),
            "mixed": doc([verdict("P1", "APPROVE"), verdict("P2", "REJECT")], "personality-2026-12-15.patch"),
            "two approved": doc([verdict("P1", "APPROVE"), verdict("P2", "APPROVE")], "personality-2026-12-15.patch"),
            "autonomy": doc([verdict("A1", "REJECT", "Protected Sections")], None, track="autonomy"),
        }
        for name, d in cases.items():
            with self.subTest(case=name):
                self.assertTrue(self.valid(d))

    def test_rejected_documents(self):
        cases = {
            "approve without patch": doc([verdict("P1", "APPROVE")], None),
            "patch without approve": doc([verdict("P1", "REJECT")], "personality-2026-12-15.patch"),
            "patch outside pending name": doc([verdict("P1", "APPROVE")], "../SOUL.md"),
            "lowercase verdict": doc([verdict("P1", "approve")], "personality-2026-12-15.patch"),
            "unknown rule": doc([verdict("P1", "REJECT", "Vibes")], None),
            "bad track": doc([], None, track="memory"),
            "bad date": doc([], None, date="15-12-2026"),
            "extra top-level field": doc([], None, applied=True),
            "missing reason": doc([{k: v for k, v in verdict("P1", "REJECT").items() if k != "reason"}], None),
            "extra verdict field": doc([dict(verdict("P1", "REJECT"), applied=True)], None),
            "verdicts not a list": doc("P1 REJECT", None),
        }
        missing = doc([], None)
        del missing["critic_model"]
        cases["missing critic_model"] = missing
        for name, d in cases.items():
            with self.subTest(case=name):
                self.assertFalse(self.valid(d))


class CriticLogCompatibilityTests(unittest.TestCase):
    def test_publish_counts_new_verdict_lines(self):
        log = (
            "## 2026-12-15 07:00 UTC — Personality Change Critic\n\n"
            "VERDICT: APPROVE proposal_id=P1 rule=Evidence Standards\n"
            "**Rule Applied:** Evidence Standards\n"
            "VERDICT: REJECT proposal_id=P2 rule=Anti-Sycophancy\n"
            "**Rule Applied:** Anti-Sycophancy\n"
            "VERDICT: REJECT proposal_id=P3 rule=Stability Rules\n\n"
            "## 2026-12-08 07:00 UTC — Personality Change Critic\n\n"
            "VERDICT: APPROVE proposal_id=P9 rule=Change Quality\n"
        )
        self.assertEqual(count_verdicts(log, "2026-12-15"), (1, 2))


class PendingDirRenderTests(DeployRenderTestCase):
    def test_default_pending_dir_and_schema_rendered_for_both_critics(self):
        for job in ("Personality Change Critic", "Autonomy Change Critic"):
            with self.subTest(job=job):
                proc = self.deploy("Lucy", "--only", job)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                prompt = self.get_rendered_prompt(job)
                self.assertIn(f"{self.memory}/pending/", prompt)
                self.assertIn(str(REPO / "artifacts" / "verdict-schema.json"), prompt)
                self.assertNotRegex(prompt, r"\{(?!PLACEHOLDERS\})[A-Z_]+\}")

    def test_configured_pending_dir_and_old_config_without_key(self):
        config = self.setup_temp_config()
        paths = config / "identity-paths.yaml"
        for content, expected in ((
            'pending_dir: "queue/critic"\n', "queue/critic/"), ('soul_path: "SOUL.md"\n', "pending/"),
                ('pending_dir: "odd|dir&x"\n', "odd|dir&x/")):
            with self.subTest(expected=expected):
                paths.write_text(content, encoding="utf-8")
                proc = self.deploy("Lucy", "--only", "Personality Change Critic", env_overrides={
                    "CONFIG_DIR": str(config), "IDENTITY_PATHS_CONFIG": str(paths)})
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn(f"{self.memory}/{expected}personality-<date>", self.get_rendered_prompt("Personality Change Critic"))


if __name__ == "__main__":
    unittest.main()
