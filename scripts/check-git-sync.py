#!/usr/bin/env python3
"""Exercise Worktrunk sync against disposable Git repositories, never this checkout."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def run(
    cwd: Path, *args: str, env: dict[str, str] | None = None, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True, check=check)


def branch_exists(repo: Path, branch: str) -> bool:
    return (
        run(repo, "git", "show-ref", "--verify", f"refs/heads/{branch}", check=False).returncode
        == 0
    )


class SyncTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="wt-sync-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.primary = self.root / "primary"
        self.remote = self.root / "remote.git"
        self.caller = self.root / "caller worktree"
        self.stale = self.root / "stale worktree"
        self.env = os.environ.copy()
        config = self.root / "user.toml"
        config.write_text("skip-shell-integration-prompt = true\n", encoding="utf-8")
        system = self.root / "system.toml"
        system.touch()
        self.env.update(WORKTRUNK_CONFIG_PATH=str(config), WORKTRUNK_SYSTEM_CONFIG_PATH=str(system))
        self.env.pop("WORKTRUNK_PROJECT_CONFIG_PATH", None)
        self.env.pop("WORKTRUNK_WORKTREE_PATH", None)

        run(self.root, "git", "init", "--bare", "--initial-branch=master", str(self.remote))
        run(self.root, "git", "init", "--initial-branch=master", str(self.primary))
        (self.primary / ".config").mkdir()
        shutil.copy2(ROOT / ".config/wt.toml", self.primary / ".config/wt.toml")
        shutil.copy2(ROOT / "Makefile", self.primary / "Makefile")
        (self.primary / "tracked.txt").write_text("master\n", encoding="utf-8")
        run(self.primary, "git", "config", "user.name", "Sync Test")
        run(self.primary, "git", "config", "user.email", "sync@example.invalid")
        run(self.primary, "git", "add", "Makefile", ".config/wt.toml", "tracked.txt")
        run(self.primary, "git", "commit", "-m", "seed")
        run(self.primary, "git", "remote", "add", "origin", str(self.remote))
        run(self.primary, "git", "push", "-u", "origin", "master")
        run(self.primary, "git", "worktree", "add", "-b", "stale", str(self.stale), "master")
        (self.stale / "tracked.txt").write_text("integrated\n", encoding="utf-8")
        run(self.stale, "git", "add", "tracked.txt")
        run(self.stale, "git", "commit", "-m", "integrated change")
        run(self.stale, "git", "push", "-u", "origin", "stale")
        run(self.primary, "git", "worktree", "add", "-b", "caller", str(self.caller), "master")

    def merge_stale(self) -> None:
        """Integrate the stale branch into master by fast-forward."""
        run(self.primary, "git", "merge", "--ff-only", "stale")
        run(self.primary, "git", "push", "origin", "master")

    def squash_stale(self) -> None:
        """Integrate the stale branch into master by squash."""
        run(self.primary, "git", "merge", "--squash", "stale")
        run(self.primary, "git", "commit", "-m", "integrate stale by squash")
        run(self.primary, "git", "push", "origin", "master")

    def add_remote_master_commit(self) -> None:
        """Advance remote master in another clone so sync must fetch and pull it."""
        update = self.root / "remote-update"
        run(self.root, "git", "clone", str(self.remote), str(update))
        run(update, "git", "config", "user.name", "Sync Test")
        run(update, "git", "config", "user.email", "sync@example.invalid")
        (update / "remote-update.txt").write_text("pulled\n", encoding="utf-8")
        run(update, "git", "add", "remote-update.txt")
        run(update, "git", "commit", "-m", "remote update")
        run(update, "git", "push", "origin", "master")

    def sync(self) -> subprocess.CompletedProcess[str]:
        command = 'set -e; eval "$(command wt config shell init bash)"; wt -y sync; pwd'
        return run(self.caller, "bash", "--noprofile", "--norc", "-c", command, env=self.env)

    def test_fast_forward_worktrees_survive_while_sync_pulls_and_prunes(self) -> None:
        """Sync returns to master, pulls and prunes refs without removing local worktrees."""
        (self.primary / ".git/info/exclude").write_text("local-only.txt\n", encoding="utf-8")
        local_file = self.stale / "local-only.txt"
        local_file.write_text("preserve these contents\n", encoding="utf-8")
        self.assertEqual(run(self.stale, "git", "status", "--porcelain").stdout, "")

        self.merge_stale()
        run(self.primary, "git", "push", "origin", "--delete", "stale")
        self.add_remote_master_commit()
        result = self.sync()

        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.splitlines()[-1], str(self.primary))
        self.assertEqual(run(self.primary, "git", "branch", "--show-current").stdout.strip(), "master")
        self.assertEqual((self.primary / "remote-update.txt").read_text(encoding="utf-8"), "pulled\n")
        self.assertTrue(self.stale.is_dir())
        self.assertTrue(self.caller.is_dir())
        self.assertTrue(branch_exists(self.primary, "stale"))
        self.assertTrue(branch_exists(self.primary, "caller"))
        self.assertEqual(local_file.read_text(encoding="utf-8"), "preserve these contents\n")
        self.assertEqual(run(self.stale, "git", "status", "--porcelain").stdout, "")
        self.assertNotEqual(
            run(
                self.primary,
                "git",
                "show-ref",
                "--verify",
                "refs/remotes/origin/stale",
                check=False,
            ).returncode,
            0,
        )

    def test_squash_merged_worktree_and_branch_survive(self) -> None:
        """A squash-integrated branch remains available with its linked worktree."""
        self.squash_stale()
        result = self.sync()
        self.assertEqual(result.returncode, 0)
        self.assertTrue(self.stale.is_dir())
        self.assertTrue(branch_exists(self.primary, "stale"))
        self.assertEqual((self.stale / "tracked.txt").read_text(encoding="utf-8"), "integrated\n")

    def test_integrated_branch_without_worktree_survives(self) -> None:
        """A local branch with no linked worktree is not removed by sync."""
        run(self.primary, "git", "branch", "branch-only", "stale")
        self.merge_stale()
        self.sync()
        self.assertTrue(branch_exists(self.primary, "branch-only"))
        self.assertFalse((self.primary / "branch-only").exists())


if __name__ == "__main__":
    unittest.main()
