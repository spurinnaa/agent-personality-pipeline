#!/usr/bin/env python3
"""Tests for proposal citation format.

The reviewer prompts and proposal template must require:
- session ID
- message ID
- a quote per piece of evidence

Run: python3 -m unittest discover tests
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "artifacts" / "proposals-template.md"
AUTONOMY_REVIEW = REPO / "prompts" / "autonomy-review.md"
PERSONALITY_REVIEW = REPO / "prompts" / "personality-review.md"

# Expected citation pattern: [session_id: msg_id] "quote"
CITATION_PATTERN = re.compile(r"\[\s*([a-zA-Z0-9_.-]+)\s*:\s*(\d+)\s*\]\s*\"([^\"]+)\"")


class ProposalTemplateTests(unittest.TestCase):
    """The template must show the required citation format."""

    def setUp(self):
        self.text = TEMPLATE.read_text(encoding="utf-8")

    def test_template_contains_citation_example(self):
        """Template must include an example with session_id:msg_id and quote."""
        # Should have at least one citation example in the Evidence section
        evidence_section = re.search(
            r"\*\*Evidence:\*\*\s*(.*?)(?:\n\*\*Proposed Change|\n###|\Z)",
            self.text,
            re.S,
        )
        self.assertIsNotNone(evidence_section, "Evidence section not found in template")

        evidence_text = evidence_section.group(1)
        # Must contain at least one citation pattern
        matches = CITATION_PATTERN.findall(evidence_text)
        self.assertGreater(
            len(matches),
            0,
            "Template Evidence section must show at least one citation example "
            "with [session_id: msg_id] \"quote\" format",
        )

    def test_citation_format_is_documented(self):
        """Template should document the required citation format."""
        self.assertIn(
            "session",
            self.text.lower(),
            "Template should mention session ID requirement",
        )
        self.assertIn(
            "message",
            self.text.lower(),
            "Template should mention message ID requirement",
        )
        self.assertIn(
            "quote",
            self.text.lower(),
            "Template should mention quote requirement",
        )


class AutonomyReviewPromptTests(unittest.TestCase):
    """Autonomy review prompt must require citations."""

    def setUp(self):
        self.text = AUTONOMY_REVIEW.read_text(encoding="utf-8")

    def test_requires_citations_in_evidence(self):
        """Prompt must instruct to cite session ID, message ID, and quote."""
        self.assertIn(
            "session",
            self.text.lower(),
            "Prompt must mention session ID in evidence requirements",
        )
        self.assertIn(
            "message",
            self.text.lower(),
            "Prompt must mention message ID in evidence requirements",
        )
        self.assertIn(
            "quote",
            self.text.lower(),
            "Prompt must mention quote in evidence requirements",
        )

    def test_citation_format_example_in_prompt(self):
        """Prompt should show the expected citation format."""
        # Look for pattern like [session_id: msg_id] "quote" or similar documentation
        has_format_doc = (
            "session_id" in self.text.lower()
            or "session id" in self.text.lower()
        ) and (
            "message_id" in self.text.lower()
            or "message id" in self.text.lower()
        ) and (
            "quote" in self.text.lower()
        )
        self.assertTrue(
            has_format_doc,
            "Prompt should document the [session_id: message_id] \"quote\" format",
        )

    def test_output_format_includes_evidence_with_citations(self):
        """Output format section must show Evidence with citations."""
        # Simple check: "Evidence" must appear somewhere after "Output:" in the document
        output_idx = self.text.lower().find("**output:**")
        self.assertNotEqual(output_idx, -1, "Output section not found")
        evidence_idx = self.text.lower().find("**evidence:**", output_idx)
        self.assertNotEqual(evidence_idx, -1, "Evidence must appear after Output section")


class PersonalityReviewPromptTests(unittest.TestCase):
    """Personality review prompt must require citations."""

    def setUp(self):
        self.text = PERSONALITY_REVIEW.read_text(encoding="utf-8")

    def test_requires_citations_in_evidence(self):
        """Prompt must instruct to cite session ID, message ID, and quote."""
        self.assertIn(
            "session",
            self.text.lower(),
            "Prompt must mention session ID in evidence requirements",
        )
        self.assertIn(
            "message",
            self.text.lower(),
            "Prompt must mention message ID in evidence requirements",
        )
        self.assertIn(
            "quote",
            self.text.lower(),
            "Prompt must mention quote in evidence requirements",
        )

    def test_citation_format_example_in_prompt(self):
        """Prompt should show the expected citation format."""
        has_format_doc = (
            "session_id" in self.text.lower()
            or "session id" in self.text.lower()
        ) and (
            "message_id" in self.text.lower()
            or "message id" in self.text.lower()
        ) and (
            "quote" in self.text.lower()
        )
        self.assertTrue(
            has_format_doc,
            "Prompt should document the [session_id: message_id] \"quote\" format",
        )

    def test_output_format_includes_evidence_with_citations(self):
        """Output format section must show Evidence with citations."""
        # Simple check: "Evidence" must appear somewhere after "Output:" in the document
        output_idx = self.text.lower().find("**output:**")
        self.assertNotEqual(output_idx, -1, "Output section not found")
        evidence_idx = self.text.lower().find("**evidence:**", output_idx)
        self.assertNotEqual(evidence_idx, -1, "Evidence must appear after Output section")


class CitationPatternTests(unittest.TestCase):
    """The citation regex must match the expected format."""

    def test_valid_citation_matches(self):
        test_cases = [
            ('[abc123: 42] "hello world"', "abc123", "42", "hello world"),
            ('[session_123: 5] "user said this"', "session_123", "5", "user said this"),
            ('[cron_44d210bf4711_20261130_022849: 12] "yes babe push aja"', "cron_44d210bf4711_20261130_022849", "12", "yes babe push aja"),
        ]
        for text, sid, mid, quote in test_cases:
            with self.subTest(text=text):
                m = CITATION_PATTERN.search(text)
                self.assertIsNotNone(m, f"Should match: {text}")
                self.assertEqual(m.group(1), sid)
                self.assertEqual(m.group(2), mid)
                self.assertEqual(m.group(3), quote)

    def test_invalid_citations_rejected(self):
        invalid = [
            '["hello"]',  # no session/msg
            '[abc: ] "quote"',  # missing msg_id
            '[abc: 1]',  # missing quote
            'abc: 1 "quote"',  # missing brackets
        ]
        for text in invalid:
            with self.subTest(text=text):
                m = CITATION_PATTERN.search(text)
                self.assertIsNone(m, f"Should NOT match: {text}")


if __name__ == "__main__":
    unittest.main()