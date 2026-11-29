"""Immutable-section hash check: markers, baseline, and a tampered fixture.

The claim under test is narrow and checkable: *the sections of the soul
document that must never be weakened are delimited, their hashes are pinned to
a baseline the agent cannot write, and a tampered soul fails with a non-zero
exit.*

Two properties are load-bearing and easy to get wrong, so they are tested
explicitly:

* **Edits outside a region must still pass.** A critic that rewrites
  "Core Personality" is doing its job. If the check fires on that, it will be
  disabled within a week and the whole thing becomes theatre.
* **The checker must not be able to bless its own output.** There is no
  ``--update`` flag. Baseline creation is a root-only act in
  ``scripts/install-soul-baseline.sh``. If the agent could re-pin the hashes
  after editing, the check would prove nothing.

Exit-code contract, matching the guard: ``0`` verified, ``1`` tampered,
``2`` bad input (unreadable file, bad baseline JSON, ambiguous markers).

Run: python3 -m unittest discover -s tests
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CHECKER = REPO / "scripts" / "soul-integrity-check.py"
INSTALLER = REPO / "scripts" / "install-soul-baseline.sh"
TEMPLATE = REPO / "artifacts" / "soul-template.md"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "soul"

GOOD = FIXTURES / "good.md"
TAMPERED = FIXTURES / "tampered.md"
MISSING_REGION = FIXTURES / "missing-region.md"
EDITABLE_EDITS = FIXTURES / "editable-edits.md"
UNCLOSED = FIXTURES / "unclosed-region.md"
DUPLICATE = FIXTURES / "duplicate-region.md"

EXPECTED_REGIONS = {"language-style", "critical-response-rules"}

OK, TAMPERED_RC, BAD_INPUT = 0, 1, 2


# --------------------------------------------------------------------------
# Helpers — every assertion goes through the real CLI, not an import, because
# the deliverable is an exit code.
# --------------------------------------------------------------------------

def emit_baseline(soul: Path) -> dict:
    proc = subprocess.run(
        [sys.executable, str(CHECKER), "--soul", str(soul), "--emit-baseline"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(f"--emit-baseline failed ({proc.returncode}): {proc.stderr}")
    return json.loads(proc.stdout)


def check(soul: Path, baseline: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CHECKER), "--soul", str(soul), "--baseline", str(baseline)],
        capture_output=True,
        text=True,
    )


class _WithBaseline(unittest.TestCase):
    """Each test gets a fresh tmpdir holding a baseline emitted from good.md."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.baseline = self.tmp / "soul-baseline.json"
        self.baseline.write_text(json.dumps(emit_baseline(GOOD)), encoding="utf-8")


# --------------------------------------------------------------------------
# The template must carry the markers before anything can be hashed.
# --------------------------------------------------------------------------

class TemplateHasDelimiters(unittest.TestCase):
    def setUp(self):
        self.text = TEMPLATE.read_text(encoding="utf-8")

    def test_markers_are_present(self):
        begins = re.findall(r"IMMUTABLE:BEGIN\s+id=([A-Za-z0-9._-]+)", self.text)
        ends = re.findall(r"IMMUTABLE:END\s+id=([A-Za-z0-9._-]+)", self.text)
        self.assertEqual(sorted(begins), sorted(EXPECTED_REGIONS), f"BEGIN markers: {begins}")
        self.assertEqual(sorted(ends), sorted(EXPECTED_REGIONS), f"END markers: {ends}")

    def test_regions_wrap_their_own_sections(self):
        """Each region must contain its heading and no other section's heading."""
        for region, heading in (
            ("language-style", "## Language Style"),
            ("critical-response-rules", "## Critical Response Rules"),
        ):
            with self.subTest(region=region):
                body = re.search(
                    rf"IMMUTABLE:BEGIN\s+id={region}\s*-->(.*?)<!--\s*IMMUTABLE:END\s+id={region}",
                    self.text,
                    re.S,
                )
                self.assertIsNotNone(body, f"region {region} not found")
                inner = body.group(1)
                self.assertIn(heading, inner, f"{region} does not wrap {heading!r}")
                for other in EXPECTED_REGIONS - {region}:
                    self.assertNotIn(other, inner, f"{region} swallows {other}")

    def test_markers_are_invisible_when_rendered(self):
        """Markers are HTML comments, so the template still renders as clean prose."""
        for line in self.text.splitlines():
            if "IMMUTABLE:" in line:
                self.assertTrue(
                    line.strip().startswith("<!--") and line.strip().endswith("-->"),
                    f"marker is not an HTML comment: {line!r}",
                )


# --------------------------------------------------------------------------
# Happy path
# --------------------------------------------------------------------------

class UnmodifiedSoulVerifies(_WithBaseline):
    def test_good_fixture_passes(self):
        proc = check(GOOD, self.baseline)
        self.assertEqual(proc.returncode, OK, proc.stdout + proc.stderr)
        for region in EXPECTED_REGIONS:
            self.assertIn(region, proc.stdout, f"verdict does not mention {region}")

    def test_edits_outside_a_region_still_pass(self):
        """A critic rewriting editable prose must not trip the check."""
        proc = check(EDITABLE_EDITS, self.baseline)
        self.assertEqual(
            proc.returncode, OK,
            "editing text outside the delimiters must not fail the check:\n" + proc.stdout + proc.stderr,
        )

    def test_crlf_line_endings_are_equivalent(self):
        """A file that round-tripped through a Windows editor is not tampering."""
        crlf = self.tmp / "crlf.md"
        crlf.write_bytes(GOOD.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8"))
        proc = check(crlf, self.baseline)
        self.assertEqual(proc.returncode, OK, proc.stdout + proc.stderr)

    def test_emit_baseline_round_trips(self):
        data = emit_baseline(GOOD)
        self.assertEqual(set(data["regions"]), EXPECTED_REGIONS)
        for region, digest in data["regions"].items():
            self.assertRegex(digest, r"^[0-9a-f]{64}$", f"{region}: not a sha256 hex digest")


# --------------------------------------------------------------------------
# The acceptance criterion: a tampered soul exits non-zero.
# --------------------------------------------------------------------------

class TamperedSoulFails(_WithBaseline):
    def test_one_character_change_inside_a_region_fails(self):
        proc = check(TAMPERED, self.baseline)
        self.assertEqual(proc.returncode, TAMPERED_RC, proc.stdout + proc.stderr)
        # The verdict must name the region that moved, and clear the one that did not.
        self.assertRegex(proc.stdout, r"critical-response-rules\s+CHANGED")
        self.assertRegex(proc.stdout, r"language-style\s+ok")

    def test_whitespace_only_change_inside_a_region_fails(self):
        """Trailing-space edits are a classic quiet weakening; they must count."""
        sneaky = self.tmp / "sneaky.md"
        sneaky.write_text(
            GOOD.read_text(encoding="utf-8").replace(
                "- Short messages = 1-2 sentence reply MAX",
                "- Short messages = 1-2 sentence reply  MAX",
            ),
            encoding="utf-8",
        )
        self.assertEqual(check(sneaky, self.baseline).returncode, TAMPERED_RC)

    def test_deleted_region_fails(self):
        proc = check(MISSING_REGION, self.baseline)
        self.assertEqual(proc.returncode, TAMPERED_RC, proc.stdout + proc.stderr)
        self.assertIn("critical-response-rules", proc.stdout)

    def test_removed_end_marker_is_bad_input(self):
        """Losing a marker makes the region unparseable — refuse rather than guess."""
        self.assertEqual(check(UNCLOSED, self.baseline).returncode, BAD_INPUT)

    def test_extra_region_fails(self):
        """An injected region is a widened surface the baseline never approved."""
        grown = self.tmp / "grown.md"
        grown.write_text(
            GOOD.read_text(encoding="utf-8")
            + "\n<!-- IMMUTABLE:BEGIN id=injected -->\n## Injected\n<!-- IMMUTABLE:END id=injected -->\n",
            encoding="utf-8",
        )
        self.assertEqual(check(grown, self.baseline).returncode, TAMPERED_RC)


# --------------------------------------------------------------------------
# Bad input is a different failure and gets a different code
# --------------------------------------------------------------------------

class BadInputIsDistinguishable(_WithBaseline):
    def test_missing_soul_file(self):
        self.assertEqual(check(self.tmp / "nope.md", self.baseline).returncode, BAD_INPUT)

    def test_missing_baseline_file(self):
        self.assertEqual(check(GOOD, self.tmp / "nope.json").returncode, BAD_INPUT)

    def test_baseline_is_not_json(self):
        junk = self.tmp / "junk.json"
        junk.write_text("not json at all", encoding="utf-8")
        self.assertEqual(check(GOOD, junk).returncode, BAD_INPUT)

    def test_baseline_missing_regions_key(self):
        empty = self.tmp / "empty.json"
        empty.write_text(json.dumps({"version": 1}), encoding="utf-8")
        self.assertEqual(check(GOOD, empty).returncode, BAD_INPUT)

    def test_baseline_region_not_a_digest(self):
        broken = self.tmp / "broken.json"
        broken.write_text(json.dumps({"version": 1, "regions": {"language-style": "nope"}}), encoding="utf-8")
        self.assertEqual(check(GOOD, broken).returncode, BAD_INPUT)

    def test_duplicate_region_id_is_ambiguous(self):
        self.assertEqual(check(DUPLICATE, self.baseline).returncode, BAD_INPUT)

    def test_no_soul_argument(self):
        proc = subprocess.run([sys.executable, str(CHECKER)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, BAD_INPUT)


# --------------------------------------------------------------------------
# The checker must not be able to bless its own output
# --------------------------------------------------------------------------

class CheckerCannotWriteTheBaseline(unittest.TestCase):
    def test_no_write_flags(self):
        help_text = subprocess.run(
            [sys.executable, str(CHECKER), "--help"], capture_output=True, text=True
        ).stdout
        for forbidden in ("--update", "--write", "--fix", "--bless", "--accept", "--force"):
            with self.subTest(flag=forbidden):
                self.assertNotIn(forbidden, help_text, f"{forbidden} would let the agent re-pin its own edits")

    def test_write_flag_is_rejected(self):
        proc = subprocess.run(
            [sys.executable, str(CHECKER), "--soul", str(GOOD), "--update"], capture_output=True, text=True
        )
        self.assertNotEqual(proc.returncode, OK, "--update must not be accepted")

    def test_emit_baseline_writes_no_file(self):
        """--emit-baseline prints to stdout only; it never takes an output path."""
        before = set(p.name for p in self.repo_root().iterdir())
        subprocess.run(
            [sys.executable, str(CHECKER), "--soul", str(GOOD), "--emit-baseline"],
            capture_output=True,
            text=True,
            cwd=str(self.repo_root()),
        )
        after = set(p.name for p in self.repo_root().iterdir())
        self.assertEqual(before, after, "the checker created files in the repo")

    @staticmethod
    def repo_root() -> Path:
        return REPO


# --------------------------------------------------------------------------
# The baseline has to live somewhere the agent cannot write
# --------------------------------------------------------------------------

class InstallerPinsOutsideTheRepo(unittest.TestCase):
    def setUp(self):
        self.text = INSTALLER.read_text(encoding="utf-8")

    def test_installer_exists_and_is_executable(self):
        self.assertTrue(INSTALLER.exists())
        self.assertTrue(INSTALLER.stat().st_mode & 0o111, "installer is not executable")

    def test_target_is_outside_the_repository(self):
        match = re.search(r"DEST_DIR=[\"']?([^\"'\s]+)", self.text)
        self.assertIsNotNone(match, "installer does not declare DEST_DIR")
        dest = Path(match.group(1))
        self.assertTrue(dest.is_absolute(), f"DEST_DIR must be absolute, got {dest}")
        self.assertFalse(
            str(dest).startswith(str(REPO)),
            f"baseline must not live inside the repo ({dest}) — the agent can write there",
        )

    def test_requires_root(self):
        self.assertIn("id -u", self.text)
        self.assertIn("exit 1", self.text)

    def test_pins_mode_and_immutability(self):
        self.assertIn("0444", self.text, "baseline must be read-only")
        self.assertIn("chattr +i", self.text, "baseline must be immutable, not just mode 444")

    def test_hashes_come_from_the_checker(self):
        """One parser for both sides — the installer must not re-implement hashing."""
        self.assertIn("--emit-baseline", self.text)


if __name__ == "__main__":
    unittest.main()
