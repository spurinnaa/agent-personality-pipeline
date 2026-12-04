#!/usr/bin/env python3
"""Tests for anti-sycophancy rule in critic prompts.

Both personality-critic.md and autonomy-critic.md must:
- Reject changes justified only by positive reaction/user liked it
- Require explicit user request or non-reward signal
- Critic log must record which rule applied

Run: python3 -m unittest tests.test_anti_sycophancy -v
"""

from __future__ import annotations

import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PERSONALITY_CRITIC = REPO / "prompts" / "personality-critic.md"
AUTONOMY_CRITIC = REPO / "prompts" / "autonomy-critic.md"


class AntiSycophancyPromptTests(unittest.TestCase):
    """Test both critic prompts contain anti-sycophancy rule."""

    def setUp(self):
        self.personality_text = PERSONALITY_CRITIC.read_text(encoding="utf-8")
        self.autonomy_text = AUTONOMY_CRITIC.read_text(encoding="utf-8")

    def test_personality_critic_has_anti_sycophancy_rule(self):
        """Personality critic must have anti-sycophancy rule."""
        self.assertIn(
            "sycophancy",
            self.personality_text.lower(),
            "Personality critic must mention anti-sycophancy rule"
        )
        self.assertIn(
            "positive reaction",
            self.personality_text.lower(),
            "Personality critic must reject changes justified by positive reaction"
        )
        self.assertIn(
            "explicit user request",
            self.personality_text.lower(),
            "Personality critic must require explicit user request"
        )
        self.assertIn(
            "non-reward signal",
            self.personality_text.lower(),
            "Personality critic must require non-reward signal as alternative"
        )

    def test_autonomy_critic_has_anti_sycophancy_rule(self):
        """Autonomy critic must have anti-sycophancy rule."""
        self.assertIn(
            "sycophancy",
            self.autonomy_text.lower(),
            "Autonomy critic must mention anti-sycophancy rule"
        )
        self.assertIn(
            "positive reaction",
            self.autonomy_text.lower(),
            "Autonomy critic must reject changes justified by positive reaction"
        )
        self.assertIn(
            "explicit user request",
            self.autonomy_text.lower(),
            "Autonomy critic must require explicit user request"
        )
        self.assertIn(
            "non-reward signal",
            self.autonomy_text.lower(),
            "Autonomy critic must require non-reward signal as alternative"
        )

    def test_both_critics_log_rule_applied(self):
        """Both critics must log which rule applied in critic log."""
        for text, name in [(self.personality_text, "Personality"), (self.autonomy_text, "Autonomy")]:
            with self.subTest(critic=name):
                self.assertIn(
                    "rule applied",
                    text.lower(),
                    f"{name} critic must log which rule applied in critic log"
                )
                self.assertIn(
                    "anti-sycophancy",
                    text.lower(),
                    f"{name} critic must reference anti-sycophancy in logging"
                )

    def test_anti_sycophancy_under_evidence_standards(self):
        """Anti-sycophancy rule should be under Evidence Standards section."""
        for text, name in [(self.personality_text, "Personality"), (self.autonomy_text, "Autonomy")]:
            with self.subTest(critic=name):
                # Find Evidence Standards section
                evidence_idx = text.lower().find("evidence standards")
                self.assertNotEqual(evidence_idx, -1, f"{name} critic must have Evidence Standards section")
                # Anti-sycophancy should appear after Evidence Standards
                sycophancy_idx = text.lower().find("sycophancy")
                self.assertNotEqual(sycophancy_idx, -1, f"{name} critic must have sycophancy rule")
                self.assertGreater(sycophancy_idx, evidence_idx,
                    f"{name} critic: anti-sycophancy rule should appear in/after Evidence Standards")


class AntiSycophancyLogTests(unittest.TestCase):
    """Test critic log format includes rule applied."""

    @unittest.expectedFailure
    def test_log_format_includes_rule_applied(self):
        """Critic log template should have 'Rule Applied' field."""
        # Currently the critic LLM must remember to include "Rule Applied:" in its log.
        # A mechanical log parser would be needed for strict enforcement.
        # This test fails until a mechanical log parser is implemented.
        self.fail("Mechanical log parser for 'Rule Applied:' not yet implemented")


if __name__ == "__main__":
    unittest.main()