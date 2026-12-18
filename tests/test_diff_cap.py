"""Tests for scripts/diff-cap.py — cap the change, then snapshot it.

The contract this file pins down:

* a change within the cap is committed (one commit, allowlisted paths only)
* a change over the cap is refused, and ``SOUL.md`` is restored from HEAD
  **and nothing else is touched** — that "nothing else" is the whole reason
  the restore takes an explicit pathspec instead of a bare ``git checkout .``
* a change that reaches outside the identity-file allowlist never gets
  committed, however small it is
* a repo nested inside another repo is rejected, because the outer repo on
  this machine is the user's home directory and a stray ``git add -A`` there
  would sweep up ``.env`` and ``auth.json``

Exit codes: 0 pass/nothing, 1 over cap, 2 bad input, 3 off allowlist,
4 git failure.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from gitfixtures import (
    DIFF_CAP,
    IDENTITY_FILES,
    REPO_ROOT,
    SNAPSHOT_PATHS,
    append_lines,
    commit_count,
    git,
    head,
    init_repo,
    read,
    run,
    write,
)


class DiffCapTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.repo = init_repo(self.root / "memory")
        self.baseline = head(self.repo)

    def cap(self, *args: str):
        return run(DIFF_CAP, "--repo", str(self.repo), *args)


class WithinCap(DiffCapTestCase):
    def test_small_change_is_committed(self):
        append_lines(self.repo, "SOUL.md", 5)
        proc = self.cap()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(commit_count(self.repo), 2)
        self.assertNotEqual(head(self.repo), self.baseline)

    def test_commit_message_carries_the_counts(self):
        append_lines(self.repo, "SOUL.md", 7)
        self.cap()
        subject = git(self.repo, "log", "-1", "--pretty=%s").stdout.strip()
        self.assertIn("snapshot", subject)
        self.assertIn("+7", subject)

    def test_commit_only_touches_the_changed_file(self):
        append_lines(self.repo, "SOUL.md", 3)
        self.cap()
        changed = git(
            self.repo, "show", "--pretty=", "--name-only", "HEAD"
        ).stdout.split()
        self.assertEqual(changed, ["SOUL.md"])

    def test_working_tree_is_clean_after_commit(self):
        append_lines(self.repo, "SOUL.md", 3)
        self.cap()
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")


class CapBoundary(DiffCapTestCase):
    def test_exactly_at_cap_passes(self):
        append_lines(self.repo, "SOUL.md", 40)
        proc = self.cap("--cap", "40")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(commit_count(self.repo), 2)

    def test_one_line_over_cap_fails(self):
        append_lines(self.repo, "SOUL.md", 41)
        proc = self.cap("--cap", "40")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(commit_count(self.repo), 1)

    def test_deleted_lines_count_towards_the_cap(self):
        # 20 added + 20 removed = 40 -> passes at cap 40
        append_lines(self.repo, "SOUL.md", 20)
        self.cap("--cap", "40")
        text = read(self.repo, "SOUL.md").splitlines(keepends=True)
        write(self.repo, "SOUL.md", "".join(text[:2]))
        proc = self.cap("--cap", "40")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_deleted_lines_can_push_a_change_over(self):
        # 12 lines on disk, 6 of them deleted: -6 against a cap of 5, so the
        # guard has to count removals, not just additions.
        append_lines(self.repo, "SOUL.md", 10, prefix="keep")
        text = read(self.repo, "SOUL.md").splitlines(keepends=True)
        write(self.repo, "SOUL.md", "".join(text[6:]))
        proc = self.cap("--cap", "5")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)

    def test_default_cap_comes_from_config(self):
        config = self.root / "cfg"
        shutil.copytree(REPO_ROOT / "config", config)
        limits = config / "stability-limits.yaml.example"
        limits.write_text(limits.read_text(encoding="utf-8").replace("max_lines_per_cycle: 40", "max_lines_per_cycle: 12"), encoding="utf-8")
        append_lines(self.repo, "SOUL.md", 13)
        self.assertEqual(self.cap("--dry-run").returncode, 0)
        self.assertEqual(self.cap("--dry-run", "--config", str(config)).returncode, 1)
        limits.write_text("general: {}", encoding="utf-8")
        self.assertEqual(self.cap("--dry-run", "--config", str(config)).returncode, 2)

    def test_cap_is_configurable_upwards(self):
        append_lines(self.repo, "SOUL.md", 60)
        proc = self.cap("--cap", "80")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class OverCapRestoresOnlyTheProtectedFile(DiffCapTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.soul_before = read(self.repo, "SOUL.md")
        self.memory_before = read(self.repo, "MEMORY.md")
        append_lines(self.repo, "SOUL.md", 60, prefix="drift")
        append_lines(self.repo, "MEMORY.md", 4, prefix="note")

    def test_exit_code_is_one(self):
        self.assertEqual(self.cap().returncode, 1)

    def test_soul_md_is_restored(self):
        self.cap()
        self.assertEqual(read(self.repo, "SOUL.md"), self.soul_before)

    def test_other_files_are_left_alone(self):
        self.cap()
        self.assertIn("note 0", read(self.repo, "MEMORY.md"))
        self.assertEqual(read(self.repo, "MEMORY.md"), self.memory_before + "note 0\nnote 1\nnote 2\nnote 3\n")

    def test_nothing_is_committed(self):
        self.cap()
        self.assertEqual(head(self.repo), self.baseline)
        self.assertEqual(commit_count(self.repo), 1)

    def test_staged_changes_are_restored_too(self):
        git(self.repo, "add", "--", "SOUL.md")
        self.cap()
        self.assertEqual(read(self.repo, "SOUL.md"), self.soul_before)
        staged = git(self.repo, "diff", "--cached", "--name-only").stdout.split()
        self.assertNotIn("SOUL.md", staged)

    def test_report_names_the_restored_file(self):
        proc = self.cap()
        self.assertIn("SOUL.md", proc.stdout)
        self.assertIn("restored", proc.stdout.lower())


class OffAllowlist(DiffCapTestCase):
    def test_unexpected_file_blocks_the_commit(self):
        (self.repo / "notes.txt").write_text("hi\n", encoding="utf-8")
        append_lines(self.repo, "SOUL.md", 2)
        proc = self.cap()
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(head(self.repo), self.baseline)

    def test_unexpected_file_is_not_deleted(self):
        (self.repo / "notes.txt").write_text("hi\n", encoding="utf-8")
        self.cap()
        self.assertTrue((self.repo / "notes.txt").exists())

    def test_nested_directory_is_off_allowlist(self):
        secret = self.repo / "_config"
        secret.mkdir()
        (secret / "keys.md").write_text("sk-live\n", encoding="utf-8")
        proc = self.cap()
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(head(self.repo), self.baseline)

    def test_report_lists_the_offending_path(self):
        (self.repo / "notes.txt").write_text("hi\n", encoding="utf-8")
        proc = self.cap()
        self.assertIn("notes.txt", proc.stdout)


class DryRunAndNoCommit(DiffCapTestCase):
    def test_dry_run_does_not_commit(self):
        append_lines(self.repo, "SOUL.md", 3)
        proc = self.cap("--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(head(self.repo), self.baseline)

    def test_dry_run_over_cap_does_not_restore(self):
        append_lines(self.repo, "SOUL.md", 60)
        proc = self.cap("--dry-run")
        self.assertEqual(proc.returncode, 1)
        # a dry run reports the verdict but leaves the working tree alone
        self.assertIn("line 59", read(self.repo, "SOUL.md"))

    def test_no_commit_keeps_the_change_staged_or_dirty(self):
        append_lines(self.repo, "SOUL.md", 3)
        proc = self.cap("--no-commit")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(head(self.repo), self.baseline)
        self.assertIn("line 0", read(self.repo, "SOUL.md"))


class NothingToDo(DiffCapTestCase):
    def test_clean_tree_is_a_pass(self):
        proc = self.cap()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(commit_count(self.repo), 1)

    def test_clean_tree_says_so(self):
        proc = self.cap()
        self.assertIn("nothing", proc.stdout.lower())


class BadInput(DiffCapTestCase):
    def test_missing_repo_dir(self):
        proc = run(DIFF_CAP, "--repo", str(self.root / "nope"))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_not_a_git_repo(self):
        plain = self.root / "plain"
        plain.mkdir()
        proc = run(DIFF_CAP, "--repo", str(plain))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_repo_without_baseline_commit(self):
        bare = init_repo(self.root / "fresh", baseline=False)
        proc = run(DIFF_CAP, "--repo", str(bare))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("baseline", proc.stdout.lower())

    def test_zero_cap_is_rejected(self):
        proc = self.cap("--cap", "0")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_negative_cap_is_rejected(self):
        proc = self.cap("--cap", "-5")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_non_numeric_cap_is_rejected(self):
        proc = self.cap("--cap", "lots")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_nested_repo_is_rejected(self):
        """A memory dir inside another work tree is refused outright.

        On this machine ``$HOME`` is itself a git repo, so a nested repo that
        the outer one tracks is a real hazard, not a hypothetical.
        """
        outer = init_repo(self.root / "outer", baseline=False)
        (outer / "LICENSE").write_text("x\n", encoding="utf-8")
        git(outer, "add", "--", "LICENSE")
        git(outer, "commit", "-q", "-m", "outer baseline")
        inner = outer / "memory"
        inner.mkdir()
        (inner / "SOUL.md").write_text("hello\n", encoding="utf-8")
        proc = run(DIFF_CAP, "--repo", str(inner))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("nested", proc.stdout.lower())


class JsonOutput(DiffCapTestCase):
    def test_json_pass_shape(self):
        append_lines(self.repo, "SOUL.md", 4)
        proc = self.cap("--json")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["verdict"], "pass")
        self.assertEqual(payload["cap"], 40)
        self.assertTrue(payload["committed"])
        self.assertTrue(payload["commit"])
        self.assertEqual(payload["total"], 4)
        self.assertEqual([f["path"] for f in payload["files"]], ["SOUL.md"])

    def test_json_over_cap_shape(self):
        append_lines(self.repo, "SOUL.md", 60)
        proc = self.cap("--json")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["verdict"], "over-cap")
        self.assertFalse(payload["committed"])
        self.assertEqual(payload["restored"], ["SOUL.md"])

    def test_json_nothing_shape(self):
        payload = json.loads(self.cap("--json").stdout)
        self.assertEqual(payload["verdict"], "nothing")
        self.assertEqual(payload["files"], [])


class AllowlistAgreesWithGitignore(DiffCapTestCase):
    def test_default_allow_matches_the_gitignore_negations(self):
        """The three lists that must not drift: script, template, fixtures."""
        template = (Path(__file__).resolve().parents[1] / "config" / "memory-gitignore").read_text(
            encoding="utf-8"
        )
        negated = set()
        dirs = {p.split("/")[0] for p in SNAPSHOT_PATHS if "/" in p}
        for line in template.splitlines():
            entry = line.strip()
            if not entry.startswith("!"):
                continue
            entry = entry.lstrip("!").lstrip("/").rstrip("/")
            if not entry or entry == ".gitignore" or entry.endswith("*"):
                continue
            if entry in dirs:  # the un-ignore needed to descend into memories/
                continue
            negated.add(entry)
        self.assertEqual(negated, set(SNAPSHOT_PATHS))

    def test_script_allowlist_matches_fixtures(self):
        import re

        body = (Path(__file__).resolve().parents[1] / "scripts" / "diff-cap.py").read_text(
            encoding="utf-8"
        )
        block = re.search(r"DEFAULT_ALLOW\s*=\s*\((.*?)\)", body, re.S)
        self.assertIsNotNone(block, "DEFAULT_ALLOW not found in diff-cap.py")
        names = set(re.findall(r'"([^"]+)"', block.group(1)))
        self.assertEqual(names, set(SNAPSHOT_PATHS))


class AuthorIdentity(DiffCapTestCase):
    def test_author_can_be_set_explicitly(self):
        append_lines(self.repo, "SOUL.md", 2)
        self.cap("--author-name", "Lucy Snapshot", "--author-email", "snap@local")
        author = git(self.repo, "log", "-1", "--pretty=%an <%ae>").stdout.strip()
        self.assertEqual(author, "Lucy Snapshot <snap@local>")

    def test_default_author_is_not_the_user(self):
        append_lines(self.repo, "SOUL.md", 2)
        self.cap()
        author = git(self.repo, "log", "-1", "--pretty=%an").stdout.strip()
        self.assertNotEqual(author, "Repo Config")


if __name__ == "__main__":
    unittest.main()
