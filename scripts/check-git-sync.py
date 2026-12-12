#!/usr/bin/env python3
"""Exercise the repository-local sync alias in disposable, offline Git repositories."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
REFLOG_DATE = "2020-01-01T00:00:00Z"
MERGED_AT = "2020-01-02T00:00:00Z"
FIXTURE_ENV = {
    key: value for key, value in os.environ.items()
    if not key.startswith(("GIT_", "GH_", "WORKTRUNK_", "WT_"))
    and key not in ("BASH_ENV", "ENV", "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES")
}
FIXTURE_ENV.update(
    GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file",
    GIT_AUTHOR_DATE=REFLOG_DATE, GIT_COMMITTER_DATE=REFLOG_DATE,
)


def run(cwd: Path, *args: str, env: dict[str, str] | None = None,
        check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(args, cwd=cwd, env=FIXTURE_ENV if env is None else env,
                            text=True, capture_output=True)
    if check and result.returncode:
        raise AssertionError(f"{args!r} failed ({result.returncode})\n{result.stdout}{result.stderr}")
    return result


def ref_exists(repo: Path, ref: str) -> bool:
    return run(repo, "git", "show-ref", "--verify", ref, check=False).returncode == 0


def oid(repo: Path, ref: str) -> str:
    return run(repo, "git", "rev-parse", "--verify", ref).stdout.strip()


class SyncTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="wt-sync-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.primary = self.root / "master worktree"
        self.remote = self.root / "remote.git"
        self.linked = self.root / "stale worktree"
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        config = self.root / "user.toml"
        config.write_text("skip-shell-integration-prompt = true\n", encoding="utf-8")
        system = self.root / "system.toml"
        system.touch()
        self.records = self.root / "merged.json"
        self.write_records()
        self.executable(
            self.bin_dir / "gh",
            '#!/bin/sh\n'
            '[ "$GH_HOST" = github.com ] && '
            '[ "$*" = "pr list --repo example/repo --state merged --base master --limit 1000 '
            '--json headRefName,headRefOid,isCrossRepository,mergeCommit,baseRefName,mergedAt" ] || exit 2\n'
            '[ "$GH_FIXTURE_FAIL" != 1 ] || { echo "private lookup error" >&2; exit 1; }\n'
            'cat "$GH_FIXTURE"\n',
        )
        self.env = dict(FIXTURE_ENV, PATH=f"{self.bin_dir}{os.pathsep}{FIXTURE_ENV['PATH']}",
                        WORKTRUNK_CONFIG_PATH=str(config), WORKTRUNK_SYSTEM_CONFIG_PATH=str(system),
                        GH_HOST="example.invalid", GH_FIXTURE=str(self.records))

        run(self.root, "git", "init", "--template=", "--bare", "--initial-branch=master", str(self.remote))
        run(self.root, "git", "init", "--template=", "--initial-branch=master", str(self.primary))
        files = (".config/wt.toml", "Makefile", "scripts/git-sync-cleanup.py")
        for filename in files:
            destination = self.primary / filename
            destination.parent.mkdir(exist_ok=True)
            shutil.copy2(ROOT / filename, destination)
        (self.primary / "tracked.txt").write_text("master\n", encoding="utf-8")
        self.configure_author(self.primary)
        run(self.primary, "git", "add", *files, "tracked.txt")
        run(self.primary, "git", "commit", "-m", "seed")
        run(self.primary, "git", "config", f"url.{self.remote}.insteadOf", "https://github.com/example/repo.git")
        run(self.primary, "git", "remote", "add", "origin", "https://github.com/example/repo.git")
        run(self.primary, "git", "push", "-u", "origin", "master")
        run(self.primary, "git", "worktree", "add", "-b", "stale", str(self.linked), "master")
        (self.linked / "tracked.txt").write_text("integrated\n", encoding="utf-8")
        run(self.linked, "git", "commit", "-am", "integrated change")
        self.publish_upstream("stale")
        run(self.primary, "git", "push", "origin", "--delete", "stale")

    @staticmethod
    def executable(path: Path, content: str) -> None:
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)

    @staticmethod
    def configure_author(repo: Path) -> None:
        run(repo, "git", "config", "user.name", "Sync Test")
        run(repo, "git", "config", "user.email", "sync@example.invalid")

    def sync(self, cwd: Path | None = None, *, check: bool = True) -> subprocess.CompletedProcess[str]:
        command = 'set -e; eval "$(command wt config shell init bash)"; wt -y sync; pwd'
        return run(cwd or self.primary, "bash", "--noprofile", "--norc", "-c", command,
                   env=self.env, check=check)

    def cleanup(self, cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return run(cwd, "python3", str(cwd / "scripts/git-sync-cleanup.py"), *args,
                   env=self.env, check=check)

    def publish_upstream(self, branch: str) -> None:
        run(self.primary, "git", "push", "-u", "origin", branch)

    def fast_forward(self, *, publish: bool = True) -> None:
        run(self.primary, "git", "merge", "--ff-only", "stale")
        if publish:
            run(self.primary, "git", "push", "origin", "master")

    def merge_record(self, branch: str = "stale", **overrides: object) -> dict[str, object]:
        return {
            "headRefName": branch,
            "headRefOid": oid(self.primary, f"refs/heads/{branch}"),
            "isCrossRepository": False,
            "mergeCommit": {"oid": oid(self.primary, "refs/heads/master")},
            "baseRefName": "master",
            "mergedAt": MERGED_AT,
            **overrides,
        }

    def record_merge(self, branch: str = "stale", **overrides: object) -> None:
        self.write_records(self.merge_record(branch, **overrides))

    def write_records(self, *records: object) -> None:
        self.records.write_text(json.dumps(records), encoding="utf-8")

    def add_caller(self) -> Path:
        caller = self.root / "caller worktree"
        run(self.primary, "git", "worktree", "add", "-b", "caller", str(caller), "master")
        return caller

    def publish_master_update(self) -> None:
        upstream = self.root / "upstream"
        run(self.root, "git", "clone", "--template=", str(self.remote), str(upstream))
        self.configure_author(upstream)
        (upstream / "update.txt").write_text("updated\n", encoding="utf-8")
        run(upstream, "git", "add", "update.txt")
        run(upstream, "git", "commit", "-m", "upstream update")
        run(upstream, "git", "push", "origin", "master")
        run(self.primary, "git", "update-ref", "refs/remotes/origin/stale", "refs/heads/stale")
        self.assertTrue(self.remote_branch_exists("stale"))

    def branch_exists(self, branch: str = "stale") -> bool:
        return ref_exists(self.primary, f"refs/heads/{branch}")

    def remote_branch_exists(self, branch: str) -> bool:
        return ref_exists(self.primary, f"refs/remotes/origin/{branch}")

    def assert_stale_kept(self) -> None:
        self.assertTrue(self.linked.exists())
        self.assertTrue(self.branch_exists())

    def assert_stale_removed(self) -> None:
        self.assertFalse(self.linked.exists())
        self.assertFalse(self.branch_exists())

    def test_fresh_caller_returns_to_master_and_keeps_worktrees(self) -> None:
        self.fast_forward()
        self.publish_master_update()
        caller = self.add_caller()
        self.assertEqual(self.sync(caller).stdout.splitlines()[-1], str(self.primary))
        self.assertEqual((self.primary / "update.txt").read_text(encoding="utf-8"), "updated\n")
        self.assertFalse(self.remote_branch_exists("stale"))
        self.assert_stale_kept()
        self.assertTrue(caller.exists())
        self.assertTrue(self.branch_exists("caller"))

    def test_fast_forward_removes_proven_invoking_worktree_after_switch(self) -> None:
        self.fast_forward()
        self.record_merge()
        self.assertEqual(self.sync(self.linked).stdout.splitlines()[-1], str(self.primary))
        self.assert_stale_removed()

    def test_proven_branch_without_tracking_is_removed(self) -> None:
        self.fast_forward()
        self.record_merge()
        run(self.linked, "git", "branch", "--unset-upstream")
        self.sync()
        self.assert_stale_removed()

    def test_proven_squash_removes_worktree_and_keeps_live_upstream(self) -> None:
        self.publish_upstream("stale")
        run(self.primary, "git", "merge", "--squash", "stale")
        run(self.primary, "git", "commit", "-m", "integrate stale by squash")
        run(self.primary, "git", "push", "origin", "master")
        self.record_merge()
        self.sync()
        self.assert_stale_removed()
        self.assertTrue(self.remote_branch_exists("stale"))

    def test_proven_branch_only_ref_removed_without_removing_upstream(self) -> None:
        run(self.primary, "git", "branch", "direct", "master")
        self.publish_upstream("direct")
        self.record_merge("direct")
        self.sync()
        self.assertFalse(self.branch_exists("direct"))
        self.assertTrue(self.remote_branch_exists("direct"))

    def test_merged_branch_without_a_pr_record_is_kept(self) -> None:
        self.fast_forward()
        self.publish_upstream("stale")
        self.sync()
        self.assert_stale_kept()
        self.assertTrue(self.remote_branch_exists("stale"))
        run(self.linked, "git", "branch", "--unset-upstream")
        self.sync()
        self.assert_stale_kept()

    def test_unmerged_branch_survives_live_gone_and_unset_upstream(self) -> None:
        self.publish_upstream("stale")
        self.sync()
        self.assert_stale_kept()
        run(self.primary, "git", "push", "origin", "--delete", "stale")
        self.sync()
        self.assert_stale_kept()
        self.assertFalse(self.remote_branch_exists("stale"))
        run(self.linked, "git", "branch", "--unset-upstream")
        self.sync()
        self.assert_stale_kept()

    def test_advanced_tip_is_kept(self) -> None:
        self.fast_forward()
        self.record_merge()
        run(self.linked, "git", "commit", "--allow-empty", "-m", "later work")
        self.sync()
        self.assert_stale_kept()

    def test_expected_old_tip_keeps_branch_advanced_at_deletion(self) -> None:
        self.fast_forward()
        self.record_merge()
        run(self.primary, "git", "worktree", "remove", "--", str(self.linked))
        before = oid(self.primary, "refs/heads/stale")
        after = oid(self.primary, "refs/heads/stale^")
        self.assertNotEqual(before, after)
        self.executable(
            self.bin_dir / "git",
            '#!/bin/sh\n'
            'if [ "$1" = update-ref ] && [ "$2" = --no-deref ] && '
            '[ "$3" = -d ] && [ "$4" = refs/heads/stale ]; then\n'
            '  "$REAL_GIT" update-ref "$4" "$NEW_TIP" "$5" || exit 1\n'
            'fi\n'
            'exec "$REAL_GIT" "$@"\n',
        )
        self.env.update(REAL_GIT=shutil.which("git"), NEW_TIP=after)
        result = self.sync()
        self.assertEqual(oid(self.primary, "refs/heads/stale"), after)
        self.assertIn("could not remove branch stale", result.stderr)

    def test_wrong_base_and_fork_are_not_proof(self) -> None:
        self.fast_forward()
        for overrides in ({"baseRefName": "other"}, {"isCrossRepository": True}):
            with self.subTest(overrides=overrides):
                self.record_merge(**overrides)
                self.sync()
                self.assert_stale_kept()

    def test_unreachable_and_local_only_merges_are_not_proof(self) -> None:
        self.record_merge(mergeCommit={"oid": oid(self.linked, "HEAD")})
        self.sync()
        self.assert_stale_kept()
        self.fast_forward(publish=False)
        self.record_merge()
        self.sync()
        self.assert_stale_kept()

    def test_malformed_lookup_does_not_partially_clean_up(self) -> None:
        self.fast_forward()
        valid = self.merge_record()
        for invalid in (None, {**valid, "headRefOid": "a" * 41},
                        {**valid, "mergeCommit": {"oid": "b" * 39}},
                        {**valid, "mergedAt": "2020-02-30T00:00:00Z"}):
            with self.subTest(invalid=invalid):
                self.write_records(valid, invalid)
                self.assertEqual(self.sync().stderr.count("cleanup skipped"), 1)
                self.assert_stale_kept()

    def test_absent_historic_refs_are_silent_and_do_not_stop_cleanup(self) -> None:
        self.fast_forward()
        valid = self.merge_record()
        historic = {**valid, "headRefName": "deleted/historical", "mergeCommit": {"oid": "a" * 40}}
        self.write_records(historic, valid)
        result = self.sync()
        self.assertNotIn("fatal:", result.stderr)
        self.assertNotIn("cleanup skipped", result.stderr)
        self.assert_stale_removed()

    def test_branch_name_is_exact_even_with_a_tag_of_the_same_name(self) -> None:
        self.fast_forward()
        run(self.primary, "git", "tag", "stale", "refs/heads/master")
        ref = oid(self.linked, "HEAD")
        self.record_merge(headRefName="Stale")
        self.sync()
        self.assert_stale_kept()
        self.record_merge()
        self.sync()
        self.assert_stale_removed()
        self.assertEqual(oid(self.primary, "refs/tags/stale"), ref)

    def test_symbolic_branch_ref_is_not_a_candidate(self) -> None:
        self.fast_forward()
        run(self.primary, "git", "symbolic-ref", "refs/heads/alias", "refs/heads/master")
        self.record_merge("alias")
        self.sync()
        self.assertEqual(run(self.primary, "git", "symbolic-ref", "refs/heads/alias").stdout,
                         "refs/heads/master\n")

    def test_recreated_same_tip_is_not_the_merged_incarnation(self) -> None:
        self.fast_forward()
        self.record_merge()
        run(self.primary, "git", "worktree", "remove", "--", str(self.linked))
        run(self.primary, "git", "branch", "-d", "stale")
        run(self.primary, "git", "worktree", "add", "-b", "stale", str(self.linked), "master",
            env=dict(FIXTURE_ENV, GIT_COMMITTER_DATE="2020-01-03T00:00:00Z"))
        self.sync()
        self.assert_stale_kept()

    def test_exact_merge_second_is_not_old_enough(self) -> None:
        self.fast_forward()
        self.record_merge(mergedAt=REFLOG_DATE)
        self.sync()
        self.assert_stale_kept()

    def test_missing_reflog_is_not_proof(self) -> None:
        self.fast_forward()
        self.record_merge()
        run(self.primary, "git", "reflog", "expire", "--expire=all", "refs/heads/stale")
        self.sync()
        self.assert_stale_kept()

    def test_dirty_worktree_does_not_stop_unrelated_cleanup(self) -> None:
        self.fast_forward()
        run(self.primary, "git", "branch", "eligible", "master")
        self.write_records(self.merge_record(), self.merge_record("eligible"))
        local_file = self.linked / "user-data.txt"
        local_file.write_text("keep\n", encoding="utf-8")
        self.sync()
        self.assertFalse(self.branch_exists("eligible"))
        self.assertEqual(local_file.read_text(encoding="utf-8"), "keep\n")
        self.assert_stale_kept()

    def test_tracked_and_assume_unchanged_data_are_kept(self) -> None:
        self.fast_forward()
        self.record_merge()
        tracked = self.linked / "tracked.txt"
        for assume_unchanged in (False, True):
            with self.subTest(assume_unchanged=assume_unchanged):
                if assume_unchanged:
                    run(self.linked, "git", "update-index", "--assume-unchanged", "tracked.txt")
                tracked.write_text("local change\n", encoding="utf-8")
                self.sync()
                self.assertEqual(tracked.read_text(encoding="utf-8"), "local change\n")
                self.assert_stale_kept()

    def test_ignored_data_is_kept(self) -> None:
        exclude = Path(run(self.linked, "git", "rev-parse", "--git-path", "info/exclude").stdout.strip())
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("irreplaceable.txt\n", encoding="utf-8")
        artifact = self.linked / "irreplaceable.txt"
        artifact.write_text("raw run data\n", encoding="utf-8")
        self.fast_forward()
        self.record_merge()
        self.assertEqual(run(self.linked, "git", "status", "--porcelain").stdout, "")
        self.sync()
        self.assertEqual(artifact.read_text(encoding="utf-8"), "raw run data\n")
        self.assert_stale_kept()

    def test_dirty_submodule_is_kept(self) -> None:
        run(self.linked, "git", "submodule", "add", str(self.remote), "component")
        run(self.linked, "git", "commit", "-m", "add local component")
        self.fast_forward()
        self.record_merge()
        artifact = self.linked / "component" / "untracked-data"
        artifact.write_text("local data\n", encoding="utf-8")
        self.sync()
        self.assertEqual(artifact.read_text(encoding="utf-8"), "local data\n")
        self.assert_stale_kept()

    def test_primary_attached_to_candidate_is_protected(self) -> None:
        self.fast_forward()
        self.record_merge()
        run(self.primary, "git", "worktree", "remove", "--", str(self.linked))
        run(self.primary, "git", "switch", "stale")
        run(self.primary, "git", "worktree", "add", str(self.linked), "master")
        self.cleanup(self.linked)
        self.assert_stale_kept()

    def test_detached_worktree_is_not_removed(self) -> None:
        self.fast_forward()
        self.record_merge()
        run(self.linked, "git", "switch", "--detach")
        self.sync()
        self.assertTrue(self.linked.exists())

    def test_locked_worktree_is_protected(self) -> None:
        self.fast_forward()
        self.record_merge()
        run(self.primary, "git", "worktree", "lock", str(self.linked))
        self.sync()
        self.assert_stale_kept()

    def test_prunable_registration_protects_branch(self) -> None:
        self.fast_forward()
        self.record_merge()
        moved = self.root / "moved worktree"
        self.linked.rename(moved)
        self.sync()
        self.assertTrue(moved.exists())
        self.assertTrue(self.branch_exists())

    def test_detached_rebase_protects_branch_and_queued_ref(self) -> None:
        self.fast_forward()
        run(self.primary, "git", "branch", "queued", "stale")
        run(self.linked, "git", "commit", "--allow-empty", "-m", "trigger rebase")
        self.fast_forward()
        self.write_records(self.merge_record(), self.merge_record("queued"))
        editor = self.root / "sequence-editor"
        self.executable(editor, "#!/bin/sh\nsed -i '1i break' \"$1\"\n")
        run(self.linked, "git", "rebase", "--interactive", "--force-rebase", "--update-refs", "stale~2",
            env=dict(FIXTURE_ENV, GIT_SEQUENCE_EDITOR=str(editor)))
        self.assertNotEqual(run(self.linked, "git", "symbolic-ref", "HEAD", check=False).returncode, 0)
        self.sync()
        self.assert_stale_kept()
        self.assertTrue(self.branch_exists("queued"))
        run(self.linked, "git", "rebase", "--abort")

    def test_detached_bisect_protects_branch(self) -> None:
        run(self.linked, "git", "commit", "--allow-empty", "-m", "bisect midpoint")
        run(self.linked, "git", "commit", "--allow-empty", "-m", "bisect bad")
        self.fast_forward()
        self.record_merge()
        run(self.linked, "git", "bisect", "start", "stale", "stale~3")
        self.assertNotEqual(run(self.linked, "git", "symbolic-ref", "HEAD", check=False).returncode, 0)
        self.sync()
        self.assert_stale_kept()
        run(self.linked, "git", "bisect", "reset")

    def test_active_cherry_pick_protects_clean_linked_worktree(self) -> None:
        parent = oid(self.primary, "master")
        tree = oid(self.primary, "master^{tree}")
        empty = run(self.primary, "git", "commit-tree", tree, "-p", parent, "-m", "empty change").stdout.strip()
        self.fast_forward()
        self.record_merge()
        self.assertNotEqual(run(self.linked, "git", "cherry-pick", empty, check=False).returncode, 0)
        self.sync()
        self.assert_stale_kept()
        run(self.linked, "git", "cherry-pick", "--abort")

    def test_lookup_failure_still_allows_pull_and_fetch(self) -> None:
        self.fast_forward()
        self.record_merge()
        self.publish_master_update()
        self.env["GH_FIXTURE_FAIL"] = "1"
        result = self.sync()
        self.assertEqual(result.stderr.count("cleanup skipped"), 1)
        self.assertNotIn("private lookup error", result.stderr)
        self.assertEqual((self.primary / "update.txt").read_text(encoding="utf-8"), "updated\n")
        self.assertFalse(self.remote_branch_exists("stale"))
        self.assert_stale_kept()

    def test_pull_failure_leaves_proven_worktree_intact(self) -> None:
        self.fast_forward()
        self.record_merge()
        self.remote.rename(self.root / "offline.git")
        self.assertNotEqual(self.sync(check=False).returncode, 0)
        self.assert_stale_kept()

    def test_help_and_invalid_arguments_run_no_git_commands(self) -> None:
        self.fast_forward()
        self.record_merge()
        self.executable(self.bin_dir / "git", '#!/bin/sh\ntouch "$GIT_INVOCATION"\nexit 1\n')
        marker = self.root / "git-invoked"
        self.env["GIT_INVOCATION"] = str(marker)
        self.assertIn("usage:", self.cleanup(self.primary, "--help").stdout)
        for args in (("--invalid",), ("branch",)):
            with self.subTest(args=args):
                invalid = self.cleanup(self.primary, *args, check=False)
                self.assertNotEqual(invalid.returncode, 0)
                self.assertIn("unrecognized arguments", invalid.stderr)
        self.assertFalse(marker.exists())
        self.assert_stale_kept()


if __name__ == "__main__":
    unittest.main()
