"""Tests for scripts/rollback.sh — undo a snapshot without losing history.

A rollback here means ``git revert``: the bad snapshot stays in the log and a
new commit undoes it. ``git reset --hard`` would erase the evidence of what
happened to the identity file, which is the one thing this repo exists to keep.

Exit codes: 0 ok, 1 nothing to roll back, 2 bad input, 3 commit touches a
non-identity path, 5 revert conflict.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from gitfixtures import (
    ROLLBACK,
    append_lines,
    commit_count,
    git,
    head,
    init_repo,
    read,
    run,
    write,
)


class RollbackTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.repo = init_repo(self.root / "memory")
        self.baseline = head(self.repo)
        self.baseline_text = read(self.repo, "SOUL.md")

    def roll(self, *args: str):
        return run(ROLLBACK, "--repo", str(self.repo), *args)

    def snapshot(self, n: int = 3, name: str = "SOUL.md") -> None:
        append_lines(self.repo, name, n, prefix="added")
        git(self.repo, "add", "--", name)
        git(self.repo, "commit", "-q", "-m", f"snapshot: +{n}")


class List(RollbackTestCase):
    def test_list_succeeds_on_a_repo_with_only_a_baseline(self):
        proc = self.roll("--list")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("baseline", proc.stdout)

    def test_list_shows_snapshots_newest_first(self):
        self.snapshot(2)
        self.snapshot(5)
        proc = self.roll("--list")
        lines = [ln for ln in proc.stdout.splitlines() if "snapshot" in ln]
        self.assertGreaterEqual(len(lines), 2)
        self.assertIn("+5", lines[0])


class RevertOne(RollbackTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.snapshot(5)
        self.after = read(self.repo, "SOUL.md")

    def test_exit_code_zero(self):
        self.assertEqual(self.roll().returncode, 0)

    def test_content_returns_to_baseline(self):
        self.roll()
        self.assertEqual(read(self.repo, "SOUL.md"), self.baseline_text)

    def test_history_is_preserved_not_rewritten(self):
        before = commit_count(self.repo)
        self.roll()
        self.assertEqual(commit_count(self.repo), before + 1)
        subjects = git(self.repo, "log", "--pretty=%s").stdout
        self.assertIn("snapshot", subjects)

    def test_rollback_commit_message_says_so(self):
        self.roll()
        subject = git(self.repo, "log", "-1", "--pretty=%s").stdout.strip().lower()
        self.assertIn("rollback", subject)

    def test_working_tree_clean_after_rollback(self):
        self.roll()
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")


class RevertTwo(RollbackTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.snapshot(3)
        self.first_text = read(self.repo, "SOUL.md")
        self.snapshot(4)
        self.assertEqual(read(self.repo, "SOUL.md"), self.first_text + "added 0\nadded 1\nadded 2\nadded 3\n")

    def test_one_step_reaches_the_first_snapshot_state(self):
        proc = self.roll("--steps", "1")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(read(self.repo, "SOUL.md"), self.first_text)

    def test_two_steps_reach_the_baseline(self):
        proc = self.roll("--steps", "2")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(read(self.repo, "SOUL.md"), self.baseline_text)

    def test_more_steps_than_snapshots_exits_one(self):
        proc = self.roll("--steps", "3")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)


class DryRun(RollbackTestCase):
    def test_dry_run_changes_nothing(self):
        self.snapshot(4)
        before_head = head(self.repo)
        before_text = read(self.repo, "SOUL.md")
        proc = self.roll("--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(head(self.repo), before_head)
        self.assertEqual(read(self.repo, "SOUL.md"), before_text)

    def test_dry_run_reports_what_would_change(self):
        self.snapshot(4)
        proc = self.roll("--dry-run")
        self.assertIn("SOUL.md", proc.stdout)


class NothingToRollBack(RollbackTestCase):
    def test_only_a_baseline_exits_one(self):
        proc = self.roll()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)

    def test_asking_for_more_steps_than_exist_exits_one(self):
        self.snapshot(2)
        proc = self.roll("--steps", "5")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)


class BadInput(RollbackTestCase):
    def test_missing_dir(self):
        proc = run(ROLLBACK, "--repo", str(self.root / "nope"))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_not_a_git_repo(self):
        plain = self.root / "plain"
        plain.mkdir()
        proc = run(ROLLBACK, "--repo", str(plain))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_zero_steps_is_rejected(self):
        self.snapshot(2)
        proc = self.roll("--steps", "0")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_non_numeric_steps_is_rejected(self):
        proc = self.roll("--steps", "many")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)


class OffAllowlistCommit(RollbackTestCase):
    def test_refuses_to_revert_a_commit_that_touched_other_files(self):
        (self.repo / "notes.txt").write_text("oops\n", encoding="utf-8")
        git(self.repo, "add", "--", "notes.txt")
        git(self.repo, "commit", "-q", "-m", "snapshot: includes a stray file")
        proc = self.roll()
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("notes.txt", proc.stdout)

    def test_refusal_leaves_the_repo_untouched(self):
        (self.repo / "notes.txt").write_text("oops\n", encoding="utf-8")
        git(self.repo, "add", "--", "notes.txt")
        git(self.repo, "commit", "-q", "-m", "snapshot: stray")
        before = head(self.repo)
        self.roll()
        self.assertEqual(head(self.repo), before)


if __name__ == "__main__":
    unittest.main()
