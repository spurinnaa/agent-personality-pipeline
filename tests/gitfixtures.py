"""Shared helpers for the snapshot tests.

Every test here builds a *real* git repository in a temp dir and runs the real
scripts as subprocesses. Nothing is mocked: the whole point of these guards is
that they touch git for real, so a fake git would prove nothing.

Isolation notes:
  * ``GIT_CONFIG_GLOBAL`` / ``GIT_CONFIG_SYSTEM`` point at /dev/null so the
    developer's own git config cannot change a verdict.
  * Author/committer identity is set per-repo with ``git config``, *not* via
    ``GIT_AUTHOR_*`` env vars — env vars would override the ``git -c`` identity
    the scripts pass on the command line, and we want to test that path.
  * Dates are pinned so commit messages and ordering are deterministic.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"

DIFF_CAP = SCRIPTS / "diff-cap.py"
ROLLBACK = SCRIPTS / "rollback.sh"
INIT_MEMORY_REPO = SCRIPTS / "init-memory-repo.sh"
DEPLOY_CRON = SCRIPTS / "deploy-cron.sh"

# The identity files the snapshot repo is allowed to track. Kept in sync with
# DEFAULT_ALLOW in scripts/diff-cap.py and the negation list in
# config/memory-gitignore — a test asserts all three agree.
IDENTITY_FILES = (
    "SOUL.md",
    "USER.md",
    "MEMORY.md",
    "personality-proposals.md",
    "autonomy-proposals.md",
    "personality-critic-log.md",
    "autonomy-critic-log.md",
)

# On a real install the loaded USER.md/MEMORY.md live under memories/, so the
# snapshot has to reach one level down as well. Everything else in that folder
# (notably memories/_config/) must stay invisible to git.
MEMORIES_FILES = (
    "memories/SOUL.md",
    "memories/USER.md",
    "memories/MEMORY.md",
)

SNAPSHOT_PATHS = IDENTITY_FILES + MEMORIES_FILES

FIXED_DATE = "2026-01-01T00:00:00+0000"


def git_env(**overrides: str) -> dict[str, str]:
    """Environment that keeps git away from the developer's real config."""
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    env["GIT_AUTHOR_DATE"] = FIXED_DATE
    env["GIT_COMMITTER_DATE"] = FIXED_DATE
    env.pop("GIT_AUTHOR_NAME", None)
    env.pop("GIT_AUTHOR_EMAIL", None)
    env.pop("GIT_COMMITTER_NAME", None)
    env.pop("GIT_COMMITTER_EMAIL", None)
    # Required API keys for deploy-cron.sh
    env.setdefault("OPENROUTER_API_KEY", "test")
    env.setdefault("ANTHROPIC_API_KEY", "test")
    env.update(overrides)
    return env


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=git_env(),
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed ({proc.returncode}) in {repo}\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
        )
    return proc


def init_repo(path: Path, *, baseline: bool = True) -> Path:
    """Create a git repo at *path* with identity configured.

    With ``baseline=True`` an initial commit is created holding the identity
    files, which is what ``init-memory-repo.sh`` leaves behind.
    """
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Repo Config")
    git(path, "config", "user.email", "repo@example.com")
    if baseline:
        for name in IDENTITY_FILES:
            (path / name).write_text(f"# {name}\nbaseline\n", encoding="utf-8")
        git(path, "add", "--", *IDENTITY_FILES)
        git(path, "commit", "-q", "-m", "baseline")
    return path


def run(script: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run a script from the repo, with a git-isolated environment."""
    if script.suffix == ".py":
        cmd = [sys.executable, str(script), *args]
    else:
        cmd = [str(script), *args]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else str(REPO_ROOT),
        env=git_env(),
    )


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def commit_count(repo: Path) -> int:
    proc = git(repo, "rev-list", "--count", "HEAD", check=False)
    if proc.returncode != 0:
        return 0
    return int(proc.stdout.strip())


def tracked(repo: Path) -> list[str]:
    return sorted(git(repo, "ls-files").stdout.split())


def read(repo: Path, name: str) -> str:
    return (repo / name).read_text(encoding="utf-8")


def write(repo: Path, name: str, text: str) -> None:
    (repo / name).write_text(text, encoding="utf-8")


def append_lines(repo: Path, name: str, count: int, prefix: str = "line") -> None:
    with (repo / name).open("a", encoding="utf-8") as fh:
        for i in range(count):
            fh.write(f"{prefix} {i}\n")


def dirty_status(repo: Path) -> str:
    return git(repo, "status", "--porcelain").stdout.strip()
