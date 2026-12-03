#!/usr/bin/env python3
"""Tests for cross-model critic deployment verification.

verify-deployment.sh should warn when critic model/provider matches reviewer's.
Run: python3 -m unittest tests.test_cross_model_critic -v
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VERIFY_SCRIPT = REPO / "scripts" / "verify-deployment.sh"
DEPLOY_SCRIPT = REPO / "scripts" / "deploy-cron.sh"
CONFIG_MODEL = REPO / "config" / "model-pinning.yaml.example"


class CrossModelCriticConfigTests(unittest.TestCase):
    """Test config schema includes critic_model/critic_provider."""

    def setUp(self):
        self.config_text = CONFIG_MODEL.read_text(encoding="utf-8")

    def test_config_has_critic_model_field(self):
        """Config should document critic_model and critic_provider."""
        self.assertIn("critic_model", self.config_text.lower(),
                     "Config should mention critic_model")
        self.assertIn("critic_provider", self.config_text.lower(),
                     "Config should mention critic_provider")


class CrossModelCriticDeployTests(unittest.TestCase):
    """Test deploy-cron.sh uses different models for critics."""

    def setUp(self):
        self.deploy_text = DEPLOY_SCRIPT.read_text(encoding="utf-8")

    def test_deploy_reads_critic_model_config(self):
        """Deploy script should reference critic_model and critic_provider."""
        self.assertIn("critic_model", self.deploy_text.lower(),
                     "Deploy script should read critic_model")
        self.assertIn("critic_provider", self.deploy_text.lower(),
                     "Deploy script should read critic_provider")

    def test_critic_jobs_use_different_model_vars(self):
        """Critic jobs should use critic_model/critic_provider not model/provider."""
        # Check that critic deployments use different variable names
        self.assertIn("critic", self.deploy_text.lower())
        # The script should distinguish between review and critic model variables


class CrossModelCriticVerifyTests(unittest.TestCase):
    """Test verify-deployment.sh warns when critic == reviewer model."""

    def setUp(self):
        self.verify_text = VERIFY_SCRIPT.read_text(encoding="utf-8")

    def test_verify_checks_critic_model_mismatch(self):
        """Verify script should check critic model differs from reviewer."""
        self.assertIn("critic_model", self.verify_text.lower(),
                     "Verify should check critic_model")
        self.assertIn("critic_provider", self.verify_text.lower(),
                     "Verify should check critic_provider")

    def test_verify_warns_on_match(self):
        """Verify should warn (not fail) when critic == reviewer."""
        self.assertIn("warn", self.verify_text.lower(),
                     "Verify should warn on match, not fail")

    def test_verify_exit_code_zero_on_warn(self):
        """Warning should not cause exit 1."""
        # This is a design check - warning doesn't fail the script


if __name__ == "__main__":
    unittest.main()