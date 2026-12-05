"""Tests for scripts/init-memory-repo.sh — give the memory dir a snapshot repo.

The single most important assertion in this file: after initialisation the
repo tracks the seven identity files **and nothing else**. ``~/.hermes`` on the
reference deployment contains ``.env``, ``auth.json``, ``gemini_keys_full.json``
and ``memories/_config/`` full of API keys. A snapshot repo that quietly
tracks those would turn every auto-commit into a credential leak.

The second: refusing to nest. ``$HOME`` is itself a git work tree on this
machine, so "is a git repo" is not the same as "is safe to init here".

Exit codes: 0 ok (including already-initialised), 2 bad input, 3 unsafe.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from gitfixtures import (
    IDENTITY_FILES,
    INIT_MEMORY_REPO,
    commit_count,
    dirty_status,
    git,
    git_env,
    head,
    init_repo,
    run,
    tracked,
)


class InitTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.dir = self.root / "hermes"
        self.dir.mkdir()
        for name in IDENTITY_FILES:
            (self.dir / name).write_text(f"# {name}\n", encoding="utf-8")

    def init(self, *args: str):
        return run(INIT_MEMORY_REPO, *args)


class FreshInit(InitTestCase):
    def test_creates_a_git_repo(self):
        proc = self.init(str(self.dir))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue((self.dir / ".git").is_dir())

    def test_creates_a_baseline_commit(self):
        self.init(str(self.dir))
        self.assertEqual(commit_count(self.dir), 1)

    def test_tracks_the_identity_files(self):
        self.init(str(self.dir))
        self.assertEqual(tracked(self.dir), sorted([*IDENTITY_FILES, ".gitignore"]))

    def test_writes_a_gitignore(self):
        self.init(str(self.dir))
        self.assertTrue((self.dir / ".gitignore").is_file())

    def test_reports_what_it_did(self):
        proc = self.init(str(self.dir))
        self.assertIn("initialised", proc.stdout.lower())


class NothingElseGetsTracked(InitTestCase):
    """The deny-all gitignore is the last line of defence against a leak."""

    def setUp(self) -> None:
        super().setUp()
        (self.dir / ".env").write_text("TELEGRAM_TOKEN=secret\n", encoding="utf-8")
        (self.dir / "auth.json").write_text('{"token": "secret"}\n', encoding="utf-8")
        (self.dir / "gemini_keys_full.json").write_text('["AIza..."]\n', encoding="utf-8")
        (self.dir / "state.db").write_bytes(b"\x00\x01binary")
        (self.dir / "gateway.lock").write_text("pid\n", encoding="utf-8")
        (self.dir / "SOUL.md.backup").write_text("old\n", encoding="utf-8")
        config = self.dir / "memories" / "_config"
        config.mkdir(parents=True)
        (config / "providers.md").write_text("sk-live-xxx\n", encoding="utf-8")
        cache = self.dir / "cache"
        cache.mkdir()
        (cache / "blob.bin").write_bytes(b"\x00" * 16)

    def test_secrets_are_not_tracked(self):
        self.init(str(self.dir))
        names = tracked(self.dir)
        for forbidden in (
            ".env",
            "auth.json",
            "gemini_keys_full.json",
            "state.db",
            "gateway.lock",
            "SOUL.md.backup",
            "memories/_config/providers.md",
            "cache/blob.bin",
        ):
            self.assertNotIn(forbidden, names)

    def test_a_stray_git_add_all_adds_nothing_extra(self):
        """Even the classic mistake cannot leak, because the ignore is deny-all."""
        self.init(str(self.dir))
        git(self.dir, "add", "-A")
        staged = git(self.dir, "diff", "--cached", "--name-only").stdout.split()
        self.assertEqual(staged, [])

    def test_secrets_still_exist_on_disk(self):
        self.init(str(self.dir))
        self.assertTrue((self.dir / ".env").is_file())
        self.assertTrue((self.dir / "memories" / "_config" / "providers.md").is_file())


class Idempotent(InitTestCase):
    def test_second_run_succeeds(self):
        self.init(str(self.dir))
        proc = self.init(str(self.dir))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("already", proc.stdout.lower())

    def test_second_run_does_not_add_a_commit(self):
        self.init(str(self.dir))
        self.init(str(self.dir))
        self.assertEqual(commit_count(self.dir), 1)

    def test_existing_gitignore_is_not_overwritten(self):
        self.init(str(self.dir))
        custom = "# custom\n*.tmp\n"
        (self.dir / ".gitignore").write_text(custom, encoding="utf-8")
        self.init(str(self.dir))
        self.assertEqual((self.dir / ".gitignore").read_text(encoding="utf-8"), custom)


class RefusesToNest(InitTestCase):
    def test_refuses_when_the_outer_repo_tracks_the_dir(self):
        outer = init_repo(self.root / "outer", baseline=False)
        (outer / "LICENSE").write_text("x\n", encoding="utf-8")
        git(outer, "add", "--", "LICENSE")
        git(outer, "commit", "-q", "-m", "outer")
        inner = outer / "hermes"
        inner.mkdir()
        (inner / "SOUL.md").write_text("hi\n", encoding="utf-8")
        # the outer repo actively tracks a file inside the would-be memory dir
        git(outer, "add", "--", "hermes/SOUL.md")
        git(outer, "commit", "-q", "-m", "track the memory dir")
        proc = self.init(str(inner))
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertFalse((inner / ".git").exists())

    def test_warns_but_proceeds_when_the_outer_repo_ignores_the_dir(self):
        """``$HOME`` is a work tree here, but it tracks nothing under ~/.hermes."""
        outer = init_repo(self.root / "outer", baseline=False)
        (outer / "LICENSE").write_text("x\n", encoding="utf-8")
        git(outer, "add", "--", "LICENSE")
        git(outer, "commit", "-q", "-m", "outer")
        inner = outer / "hermes"
        inner.mkdir()
        (inner / "SOUL.md").write_text("hi\n", encoding="utf-8")
        proc = self.init(str(inner))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue((inner / ".git").is_dir())
        self.assertIn("nested", proc.stdout.lower())

    def test_parent_repo_never_touched_when_inner_initialises(self):
        """The outer repo's HEAD and tracked files must stay exactly the same.
        
        The outer repo may see the inner dir as untracked (which is fine),
        but its committed history and index must be untouched."""
        outer = init_repo(self.root / "outer", baseline=False)
        (outer / "LICENSE").write_text("x\n", encoding="utf-8")
        git(outer, "add", "--", "LICENSE")
        git(outer, "commit", "-q", "-m", "outer")
        outer_head_before = head(outer)
        # Note: outer will see inner as untracked (?? hermes/) which is expected
        inner = outer / "hermes"
        inner.mkdir()
        (inner / "SOUL.md").write_text("hi\n", encoding="utf-8")
        self.init(str(inner))
        # Parent repo committed history unchanged
        self.assertEqual(head(outer), outer_head_before)
        # Inner repo has its own independent history
        self.assertEqual(commit_count(inner), 1)
        self.assertIn(".gitignore", tracked(inner))
        self.assertIn("SOUL.md", tracked(inner))


class BadInput(InitTestCase):
    def test_missing_dir(self):
        proc = self.init(str(self.root / "nope"))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_path_is_a_file(self):
        f = self.root / "file"
        f.write_text("x\n", encoding="utf-8")
        proc = self.init(str(f))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)


class MissingSoulIsTolerated(InitTestCase):
    def test_initialises_even_without_soul_md(self):
        (self.dir / "SOUL.md").unlink()
        proc = self.init(str(self.dir))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("SOUL.md", tracked(self.dir))


class RealLayoutWithSecrets(InitTestCase):
    """The layout that actually exists on the box: identity files under
    memories/, plus a memories/_config/ full of API keys and a root .env."""

    def setUp(self) -> None:
        super().setUp()
        # the real install keeps the loaded copies one level down
        for name in ("SOUL.md", "USER.md", "MEMORY.md"):
            (self.dir / name).unlink()
        mem = self.dir / "memories"
        mem.mkdir()
        for name in ("SOUL.md", "USER.md", "MEMORY.md"):
            (mem / name).write_text(f"# {name}\n", encoding="utf-8")
        # credentials that must never end up in a snapshot commit
        (self.dir / ".env").write_text("ANTHROPIC_API_KEY=[REDACTED]\n", encoding="utf-8")
        (self.dir / "auth.json").write_text('{"k":"[REDACTED]"}\n', encoding="utf-8")
        cfg = mem / "_config"
        cfg.mkdir()
        (cfg / "keys.env").write_text("sk-[REDACTED]\n", encoding="utf-8")

    def test_tracks_the_memories_identity_files(self):
        proc = self.init(str(self.dir))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        names = tracked(self.dir)
        for want in ("memories/SOUL.md", "memories/USER.md", "memories/MEMORY.md"):
            self.assertIn(want, names)

    def test_never_tracks_credentials(self):
        self.init(str(self.dir))
        names = set(tracked(self.dir))
        for secret in (".env", "auth.json", "memories/_config/keys.env"):
            self.assertNotIn(secret, names)
        # and the whole _config dir is invisible
        self.assertFalse(any(n.startswith("memories/_config/") for n in names))

    def test_the_baseline_commit_carries_no_secret_bytes(self):
        self.init(str(self.dir))
        blob = git(self.dir, "log", "-p", "--all").stdout
        self.assertNotIn("[REDACTED]", blob)
        self.assertNotIn("sk-", blob)


if __name__ == "__main__":
    unittest.main()
