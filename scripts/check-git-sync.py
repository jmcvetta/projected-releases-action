#!/usr/bin/env python3
"""Exercise the real sync alias in disposable repositories without GitHub access."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def run(cwd, *args, env=None, check=True):
    return subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True, check=check)


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wt-sync-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.primary = self.root / "primary"
        self.remote = self.root / "remote.git"
        self.caller = self.root / "caller worktree"
        self.stale = self.root / "stale worktree"
        self.env = os.environ.copy()
        config = self.root / "user.toml"
        config.write_text("skip-shell-integration-prompt = true\n")
        system = self.root / "system.toml"
        system.touch()
        self.env.update(WORKTRUNK_CONFIG_PATH=str(config), WORKTRUNK_SYSTEM_CONFIG_PATH=str(system))
        self.env.pop("WORKTRUNK_PROJECT_CONFIG_PATH", None)
        self.env.pop("WORKTRUNK_WORKTREE_PATH", None)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text('#!/bin/sh\n[ "$1 $2 $3 $4" = "pr list --repo example/repo" ] || exit 3\n[ ! -e "$SYNC_FAIL" ] || exit 1\ncat "$SYNC_RECORDS"\n')
        gh.chmod(0o755)
        self.records = self.root / "records.json"
        self.records.write_text("[]")
        self.env.update(PATH=str(bin_dir) + os.pathsep + self.env["PATH"],
                        SYNC_RECORDS=str(self.records), SYNC_FAIL=str(self.root / "fail"))
        run(self.root, "git", "init", "--bare", "--initial-branch=master", str(self.remote))
        run(self.root, "git", "init", "--initial-branch=master", str(self.primary))
        (self.primary / ".config").mkdir()
        (self.primary / "scripts").mkdir()
        for name in (".config/wt.toml", "Makefile", "scripts/git-sync-cleanup.py"):
            shutil.copy2(ROOT / name, self.primary / name)
        (self.primary / "tracked.txt").write_text("master\n")
        run(self.primary, "git", "config", "user.name", "Sync Test")
        run(self.primary, "git", "config", "user.email", "sync@example.invalid")
        run(self.primary, "git", "add", "Makefile", ".config/wt.toml", "scripts/git-sync-cleanup.py", "tracked.txt")
        run(self.primary, "git", "commit", "-m", "seed")
        run(self.primary, "git", "config", f"url.{self.remote}.insteadOf", "https://github.com/example/repo.git")
        run(self.primary, "git", "remote", "add", "origin", "https://github.com/example/repo.git")
        run(self.primary, "git", "push", "-u", "origin", "master")
        run(self.primary, "git", "worktree", "add", "-b", "stale", str(self.stale), "master")
        (self.stale / "tracked.txt").write_text("integrated\n")
        run(self.stale, "git", "add", "tracked.txt")
        run(self.stale, "git", "commit", "-m", "integrated")
        run(self.stale, "git", "push", "-u", "origin", "stale")
        run(self.primary, "git", "worktree", "add", "-b", "caller", str(self.caller), "master")

    def git(self, *args):
        return run(self.primary, "git", *args).stdout.strip()

    def exists(self, branch):
        return run(self.primary, "git", "show-ref", "--verify", f"refs/heads/{branch}", check=False).returncode == 0

    def integrate(self, squash=False):
        tip = self.git("rev-parse", "stale")
        if squash:
            self.git("merge", "--squash", "stale")
            self.git("commit", "-m", "squash")
        else:
            self.git("merge", "--ff-only", "stale")
        self.git("push", "origin", "master")
        return {"headRefName": "stale", "headRefOid": tip, "baseRefName": "master",
                "isCrossRepository": False, "mergeCommit": {"oid": self.git("rev-parse", "master")}}

    def sync(self):
        command = 'set -e; eval "$(command wt config shell init bash)"; wt -y sync; pwd'
        return run(self.caller, "bash", "--noprofile", "--norc", "-c", command, env=self.env)

    def test_verified_merges_and_branch_only(self):
        for squash in (False, True):
            with self.subTest(squash=squash):
                if squash:
                    self.tearDown()
                    self.setUp()
                record = self.integrate(squash)
                self.git("branch", "branch-only", "stale")
                other = dict(record, headRefName="branch-only")
                self.records.write_text(json.dumps([record, other]))
                self.sync()
                self.assertFalse(self.stale.exists())
                self.assertFalse(self.exists("stale"))
                self.assertFalse(self.exists("branch-only"))
                self.assertTrue(self.caller.exists())
                self.assertTrue(self.exists("caller"))

    def test_sync_pulls_prunes_and_keeps_fresh_caller(self):
        self.integrate()
        self.git("push", "origin", "--delete", "stale")
        update = self.root / "update"
        run(self.root, "git", "clone", str(self.remote), str(update))
        run(update, "git", "config", "user.name", "Sync Test")
        run(update, "git", "config", "user.email", "sync@example.invalid")
        (update / "update.txt").write_text("pulled\n")
        run(update, "git", "add", "update.txt")
        run(update, "git", "commit", "-m", "update")
        run(update, "git", "push", "origin", "master")
        result = self.sync()
        self.assertEqual(result.stdout.splitlines()[-1], str(self.primary))
        self.assertEqual((self.primary / "update.txt").read_text(), "pulled\n")
        self.assertFalse(self.git("branch", "-r").find("origin/stale") >= 0)
        self.assertTrue(self.caller.exists() and self.exists("caller"))
        self.assertTrue(self.stale.exists() and self.exists("stale"))

    def test_unusable_evidence_and_new_tip(self):
        record = self.integrate()
        for changed in (dict(record, baseRefName="other"), dict(record, isCrossRepository=True),
                        dict(record, headRefOid="0" * 40), dict(record, mergeCommit={"oid": "0" * 40})):
            self.records.write_text(json.dumps([changed]))
            self.sync()
            self.assertTrue(self.stale.exists() and self.exists("stale"))
        self.records.write_text(json.dumps([record]))
        (self.stale / "new.txt").write_text("new\n")
        run(self.stale, "git", "add", "new.txt")
        run(self.stale, "git", "commit", "-m", "new")
        self.sync()
        self.assertTrue(self.stale.exists() and self.exists("stale"))

    def test_failed_lookup_preserves_update(self):
        self.integrate()
        update = self.root / "failed-lookup-update"
        run(self.root, "git", "clone", str(self.remote), str(update))
        run(update, "git", "config", "user.name", "Sync Test")
        run(update, "git", "config", "user.email", "sync@example.invalid")
        (update / "after-failure.txt").write_text("updated\n")
        run(update, "git", "add", "after-failure.txt")
        run(update, "git", "commit", "-m", "remote update")
        run(update, "git", "push", "origin", "master")
        (self.root / "fail").touch()
        result = self.sync()
        self.assertEqual((self.primary / "after-failure.txt").read_text(), "updated\n")
        self.assertIn("cleanup skipped", result.stderr.lower())
        self.assertTrue(self.stale.exists() and self.exists("stale"))

    def test_changed_tip_during_branch_deletion_is_preserved(self):
        record = self.integrate()
        self.git("branch", "branch-only", "stale")
        self.records.write_text(json.dumps([dict(record, headRefName="branch-only")]))
        original_git = shutil.which("git")
        replacement = self.git("rev-parse", "caller")
        wrapper = self.root / "bin" / "git"
        wrapper.write_text(f'#!/bin/sh\nif [ "$1" = update-ref ] && [ "$3" = refs/heads/branch-only ]; then\n  {original_git} update-ref refs/heads/branch-only {replacement}\nfi\nexec {original_git} "$@"\n')
        wrapper.chmod(0o755)
        self.sync()
        self.assertTrue(self.exists("branch-only"))
        self.assertEqual(self.git("rev-parse", "branch-only"), replacement)

    def test_protected_local_data_and_lock(self):
        record = self.integrate()
        self.records.write_text(json.dumps([record]))
        for kind in ("tracked", "untracked", "ignored", "locked"):
            with self.subTest(kind=kind):
                if kind == "locked":
                    self.git("worktree", "lock", str(self.stale))
                elif kind == "tracked":
                    (self.stale / "tracked.txt").write_text("protected\n")
                else:
                    if kind == "ignored":
                        (self.primary / ".git/info/exclude").write_text("local.txt\n")
                    (self.stale / "local.txt").write_text("protected\n")
                    if kind == "ignored":
                        self.assertEqual(run(self.stale, "git", "status", "--porcelain").stdout, "")
                self.sync()
                self.assertTrue(self.stale.exists() and self.exists("stale"))
                if kind == "locked":
                    self.git("worktree", "unlock", str(self.stale))
                elif kind == "tracked":
                    self.assertEqual((self.stale / "tracked.txt").read_text(), "protected\n")
                    run(self.stale, "git", "checkout", "--", "tracked.txt")
                else:
                    self.assertEqual((self.stale / "local.txt").read_text(), "protected\n")
                    (self.stale / "local.txt").unlink()


if __name__ == "__main__":
    unittest.main()
