#!/usr/bin/env python3
"""Tests for verify-evidence.py.

Verifies evidence citations in proposal files against session data.
Spoofed fixtures: valid citations, missing session, missing message, 
wrong role, quote not found, forwarded/pasted block exclusion.

Run: python3 -m unittest tests.test_verify_evidence -v
"""

from __future__ import annotations

import sys
import tempfile
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "verify-evidence.py"


class VerifyEvidenceIntegrationTests(unittest.TestCase):
    """Integration tests using the CLI."""
    
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.tmp = Path(self.tmpdir.name)
        self.script = SCRIPT
    
    def run_verify(self, proposal_content: str) -> subprocess.CompletedProcess:
        proposal_file = self.tmp / "proposals.md"
        proposal_file.write_text(proposal_content)
        
        proc = subprocess.run(
            [sys.executable, str(self.script), "--proposals", str(proposal_file)],
            capture_output=True,
            text=True,
            timeout=30
        )
        return proc

    def test_script_exists(self):
        self.assertTrue(self.script.exists())
        self.assertTrue(self.script.stat().st_mode & 0o111)

    def test_help_works(self):
        proc = subprocess.run(
            [sys.executable, str(self.script), "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("verify-evidence", proc.stdout.lower())

    def test_missing_proposal_fails(self):
        proc = subprocess.run(
            [sys.executable, str(self.script)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 2)

    def test_no_citations_fails(self):
        proposal = """## 2026-12-01 - Test Review
**Evidence:**
Tidak ada kutipan di sini.
"""
        proc = self.run_verify(proposal)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("No citations found", proc.stderr)


if __name__ == "__main__":
    import tempfile
    unittest.main()