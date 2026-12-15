#!/usr/bin/env python3
"""Exercise the repository-local sync alias in disposable, offline Git repositories."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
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
        self.user_config = config
        system = self.root / "system.toml"
        system.touch()
        self.records = self.root / "merged.json"
        self.requests_file = self.root / "requests.json"
        self.rest_requests_file = self.root / "rest-requests.json"
        self.rest_requests_file.write_text("[]", encoding="utf-8")
        self.write_records()
        self.executable(
            self.bin_dir / "gh",
            '''#!/usr/bin/env python3
import json, os, sys
if os.environ.get("GH_HOST") != "github.com":
    sys.exit(2)
args = sys.argv[1:]
fixture = json.load(open(os.environ["GH_FIXTURE"]))
if args[:2] == ["api", "--method"] and len(args) == 4 and args[2] == "GET":
    endpoint = args[3]
    history_path = os.environ["GH_REST_REQUESTS"]
    history = json.load(open(history_path))
    history.append({"method": "GET", "endpoint": endpoint})
    json.dump(history, open(history_path, "w"))
    scenario = fixture.get("rest", {}).get(endpoint, {})
    if scenario.get("transport_failure"):
        print("private comparison failure", file=sys.stderr)
        sys.exit(1)
    if "raw" in scenario:
        sys.stdout.write(scenario["raw"])
        sys.exit(0)
    if "payload" in scenario:
        print(json.dumps(scenario["payload"]))
        sys.exit(0)
    sys.exit(1)
if args[:2] != ["api", "graphql"]:
    sys.exit(2)
args = args[2:]
variables = {}
while args:
    flag, value, *args = args
    if flag != "-f" or "=" not in value:
        sys.exit(2)
    key, item = value.split("=", 1)
    variables[key] = item
history_path = os.environ["GH_REQUESTS"]
history = json.load(open(history_path))
history.append({"query": variables.get("query"),
                "variables": {k: v for k, v in variables.items() if k != "query"}})
json.dump(history, open(history_path, "w"))
index = len(history) - 1
if os.environ.get("GH_FIXTURE_FAIL") == "1":
    print("private lookup error", file=sys.stderr)
    sys.exit(1)
responses = fixture.get("responses", [])
scenario = responses[index] if index < len(responses) else {}
if scenario.get("transport_failure"):
    print("private fixture failure", file=sys.stderr)
    sys.exit(1)
if "payload" in scenario:
    print(json.dumps(scenario["payload"]))
    sys.exit(0)
aliases = {}
for alias in __import__("re").findall(r"(b[0-9]+): pullRequests", variables["query"]):
    page = scenario.get("pages", {}).get(alias, {})
    branch = variables.get("branch" + alias[1:])
    nodes = page.get(
        "nodes",
        [r for r in fixture.get("records", [])
         if not isinstance(r, dict) or r.get("headRefName") == branch],
    )
    aliases[alias] = {
        "nodes": nodes,
        "pageInfo": {
            "hasNextPage": page.get("hasNextPage", False),
            "endCursor": page.get("endCursor"),
        },
    }
json.dump({"data": {"repository": aliases}}, sys.stdout)
''',
        )
        self.env = dict(FIXTURE_ENV, PATH=f"{self.bin_dir}{os.pathsep}{FIXTURE_ENV['PATH']}",
                        WORKTRUNK_CONFIG_PATH=str(config), WORKTRUNK_SYSTEM_CONFIG_PATH=str(system),
                        GH_HOST="github.com", GH_FIXTURE=str(self.records), GH_REQUESTS=str(self.requests_file),
                        GH_REST_REQUESTS=str(self.rest_requests_file))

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

    def branch_only_result(self, branch: str, **overrides: object) -> dict[str, object]:
        return {
            "kind": "branch_only",
            "branch": branch,
            "pruned": False,
            "branch_outcome": "retained_unmerged",
            "branch_checked_out_at": None,
            "detached_worktree": None,
            **overrides,
        }

    def create_branch_only_disagreement(self, name: str = "direct") -> str:
        tip = oid(self.primary, "refs/heads/stale")
        run(self.primary, "git", "branch", name, tip)
        return tip

    def write_fake_wt_json(self, stdout: str, *, returncode: int = 0,
                           stderr: str = "", before_exit: str = "") -> None:
        script = (
            "#!/usr/bin/env python3\n"
            "import os, subprocess, sys\n"
            "from pathlib import Path\n"
            f"sys.stdout.write({stdout!r})\n"
            f"sys.stderr.write({stderr!r})\n"
            f"{before_exit}\n"
            f"sys.exit({returncode})\n"
        )
        self.executable(self.bin_dir / "wt", script)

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

    def write_fixture(self, *, records: object = (), responses: object = (),
                      rest: dict[str, object] | None = None) -> None:
        payload = {"records": list(records), "responses": list(responses), "rest": rest or {}}
        self.records.write_text(json.dumps(payload), encoding="utf-8")
        self.requests_file.write_text("[]", encoding="utf-8")
        self.rest_requests_file.write_text("[]", encoding="utf-8")

    def write_records(self, *records: object) -> None:
        self.write_fixture(records=records)

    def write_responses(self, *responses: object) -> None:
        self.write_fixture(responses=responses)

    def requests(self) -> list[dict[str, object]]:
        return json.loads(self.requests_file.read_text(encoding="utf-8"))

    def rest_requests(self) -> list[dict[str, object]]:
        return json.loads(self.rest_requests_file.read_text(encoding="utf-8"))

    def page(self, **aliases: object) -> dict[str, object]:
        return {"pages": aliases}

    def add_caller(self) -> Path:
        caller = self.root / "caller worktree"
        run(self.primary, "git", "worktree", "add", "-b", "caller", str(caller), "master")
        return caller

    def set_pre_remove_hook(self, command: str) -> None:
        self.user_config.write_text(
            "skip-shell-integration-prompt = true\n"
            f"[pre-remove]\nprobe = {json.dumps(command)}\n",
            encoding="utf-8",
        )

    def registered_worktree_paths(self) -> list[str]:
        output = run(self.primary, "git", "worktree", "list", "--porcelain").stdout
        return [line.removeprefix("worktree ") for line in output.splitlines()
                if line.startswith("worktree ")]

    def add_ignored_file(self, name: str = "irreplaceable.txt") -> Path:
        raw = Path(run(self.linked, "git", "rev-parse", "--git-path", "info/exclude").stdout.strip())
        exclude = raw if raw.is_absolute() else self.linked / raw
        exclude.parent.mkdir(exist_ok=True)
        with exclude.open("a", encoding="utf-8") as handle:
            handle.write(name + "\n")
        artifact = self.linked / name
        artifact.write_text("raw run data\n", encoding="utf-8")
        return artifact

    def commit_above_stale(self) -> str:
        worktree = self.root / "pr worktree"
        run(self.primary, "git", "worktree", "add", "-b", "pr", str(worktree), "stale")
        (worktree / "pr.txt").write_text("pr change\n", encoding="utf-8")
        run(worktree, "git", "add", "pr.txt")
        run(worktree, "git", "commit", "-m", "pr change")
        head = oid(worktree, "HEAD")
        run(self.primary, "git", "worktree", "remove", "--", str(worktree))
        return head

    def create_merged_pr_above_stale(self) -> str:
        head = self.commit_above_stale()
        run(self.primary, "git", "merge", "--squash", "pr")
        run(self.primary, "git", "commit", "-m", "integrate pr by squash")
        run(self.primary, "git", "push", "origin", "master")
        run(self.primary, "git", "tag", "pr-head", "pr")
        run(self.primary, "git", "branch", "-D", "pr")
        return head

    def add_divergent_head(self) -> str:
        worktree = self.root / "other worktree"
        run(self.primary, "git", "worktree", "add", "-b", "other", str(worktree), "stale^")
        (worktree / "other.txt").write_text("other change\n", encoding="utf-8")
        run(worktree, "git", "add", "other.txt")
        run(worktree, "git", "commit", "-m", "other change")
        head = oid(worktree, "HEAD")
        run(self.primary, "git", "worktree", "remove", "--", str(worktree))
        run(self.primary, "git", "tag", "other-head", "other")
        run(self.primary, "git", "branch", "-D", "other")
        return head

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
        self.assertEqual(self.rest_requests(), [])

    def test_proven_branch_only_ref_removed_without_removing_upstream(self) -> None:
        run(self.primary, "git", "branch", "direct", "master")
        self.publish_upstream("direct")
        self.record_merge("direct")
        result = self.sync()
        self.assertFalse(self.branch_exists("direct"))
        self.assertTrue(self.remote_branch_exists("direct"))
        self.assertIn(
            "git sync: cleanup: branches removed: 1; worktrees removed: 0; candidates kept: 0",
            result.stdout,
        )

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
        self.assertEqual(self.rest_requests(), [])

    def test_moved_tip_after_planning_keeps_branch_when_worktree_removed(self) -> None:
        self.fast_forward()
        self.record_merge()
        old_tip = oid(self.primary, "refs/heads/stale")
        self.set_pre_remove_hook(
            "printf raced > raced.txt && git add raced.txt && git commit -m raced"
        )
        result = self.sync()
        new_tip = oid(self.primary, "refs/heads/stale")
        self.assertNotEqual(new_tip, old_tip)
        self.assertEqual(oid(self.primary, "refs/heads/stale^"), old_tip)
        self.assertEqual(
            run(self.primary, "git", "show", "refs/heads/stale:raced.txt").stdout,
            "raced",
        )
        self.assertFalse(self.linked.exists())
        self.assertNotIn(str(self.linked), self.registered_worktree_paths())
        self.assertIn(
            "git sync: cleanup: branches removed: 0; worktrees removed: 1; candidates kept: 1",
            result.stdout,
        )

    def test_configured_removal_retention_keeps_branch_after_worktree_removal(self) -> None:
        self.fast_forward()
        self.record_merge()
        original_tip = oid(self.primary, "refs/heads/stale")
        with self.user_config.open("a", encoding="utf-8") as handle:
            handle.write("[remove]\ndelete-branch = false\n")
        result = self.sync()
        self.assertEqual(oid(self.primary, "refs/heads/stale"), original_tip)
        self.assertFalse(self.linked.exists())
        self.assertNotIn(str(self.linked), self.registered_worktree_paths())
        self.assertIn(
            "git sync: cleanup: branches removed: 0; worktrees removed: 1; candidates kept: 1",
            result.stdout,
        )

    def test_cleanup_reports_no_eligible_branches_without_a_lookup(self) -> None:
        run(self.primary, "git", "worktree", "remove", "--", str(self.linked))
        run(self.primary, "git", "branch", "-D", "stale")
        result = self.cleanup(self.primary)
        self.assertEqual(result.stdout.strip(), "git sync: cleanup: no eligible local branches")
        self.assertEqual(self.requests(), [])

    def test_cleanup_reports_checked_branches_without_proof(self) -> None:
        result = self.cleanup(self.primary)
        self.assertEqual(result.stdout.strip(),
                         "git sync: cleanup: no usable merge proof; branches removed: 0; worktrees removed: 0")
        self.assertEqual(len(self.requests()), 1)

    def test_cleanup_reports_protected_candidate(self) -> None:
        self.fast_forward()
        self.record_merge()
        (self.linked / "user-data.txt").write_text("keep\n", encoding="utf-8")
        result = self.cleanup(self.primary)
        self.assertEqual(result.stdout.strip(),
                         "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1")
        self.assert_stale_kept()

    def test_cleanup_reports_successful_removal_counts(self) -> None:
        self.fast_forward()
        self.record_merge()
        result = self.cleanup(self.primary)
        self.assertEqual(result.stdout.strip(),
                         "git sync: cleanup: branches removed: 1; worktrees removed: 1; candidates kept: 0")
        self.assert_stale_removed()

    def test_pre_remove_hook_runs_in_verified_worktree(self) -> None:
        self.fast_forward()
        self.record_merge()
        events = self.root / "pre-remove-events"
        self.set_pre_remove_hook(f"pwd >> {shlex.quote(str(events))}")
        self.sync()
        self.assertEqual(events.read_text(encoding="utf-8"), f"{self.linked}\n")
        self.assert_stale_removed()

    def test_failing_pre_remove_hook_keeps_target_and_continues(self) -> None:
        second = self.root / "second worktree"
        run(self.primary, "git", "worktree", "add", "-b", "second", str(second), "master")
        self.fast_forward()
        self.write_records(self.merge_record("stale"), self.merge_record("second"))
        events = self.root / "pre-remove-events"
        self.set_pre_remove_hook(
            f'[ "$PWD" != {shlex.quote(str(self.linked))} ] '
            f'&& pwd >> {shlex.quote(str(events))}'
        )
        result = self.sync()
        self.assert_stale_kept()
        self.assertIn(str(self.linked), self.registered_worktree_paths())
        self.assertFalse(second.exists())
        self.assertFalse(self.branch_exists("second"))
        self.assertNotIn(str(second), self.registered_worktree_paths())
        self.assertEqual(events.read_text(encoding="utf-8"), f"{second}\n")
        self.assertIn(
            "git sync: cleanup: branches removed: 1; worktrees removed: 1; candidates kept: 1",
            result.stdout,
        )

    def test_successful_removal_leaving_worktree_registered_keeps_branch(self) -> None:
        self.fast_forward()
        self.record_merge()
        self.executable(
            self.bin_dir / "wt",
            '#!/bin/sh\n'
            'if [ "$1" = remove ]; then\n'
            '  exit 0\n'
            'fi\n'
            'exec "$REAL_WT" "$@"\n',
        )
        self.env["REAL_WT"] = shutil.which("wt")
        result = self.sync()
        self.assert_stale_kept()
        self.assertIn(str(self.linked), self.registered_worktree_paths())
        self.assertIn(
            "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
            result.stdout,
        )

    def test_branch_only_worktrunk_failure_keeps_local_and_upstream_refs(self) -> None:
        run(self.primary, "git", "branch", "direct", "master")
        self.publish_upstream("direct")
        self.record_merge("direct")
        original_tip = oid(self.primary, "refs/heads/direct")
        self.executable(self.bin_dir / "wt", "#!/bin/sh\nexit 1\n")
        result = self.cleanup(self.primary)
        self.assertEqual(oid(self.primary, "refs/heads/direct"), original_tip)
        self.assertEqual(oid(self.primary, "refs/remotes/origin/direct"), original_tip)
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
        )

    def test_branch_only_unmerged_verdict_removes_verified_branch(self) -> None:
        stale_tip = oid(self.primary, "refs/heads/stale")
        run(self.primary, "git", "branch", "direct", stale_tip)
        self.publish_upstream("direct")
        self.record_merge("direct")
        result = self.sync()
        self.assertFalse(self.branch_exists("direct"))
        self.assertEqual(oid(self.primary, "refs/remotes/origin/direct"), stale_tip)
        self.assert_stale_kept()
        self.assertIn(str(self.linked), self.registered_worktree_paths())
        self.assertIn(
            "git sync: cleanup: branches removed: 1; worktrees removed: 0; candidates kept: 0",
            result.stdout,
        )
        self.assertIn("removed verified branch direct", result.stderr)
        self.assertNotIn("wt remove -D", result.stdout + result.stderr)
        self.assertNotIn("unmerged changes", result.stdout + result.stderr)
        second = self.sync()
        self.assertFalse(self.branch_exists("direct"))
        self.assertEqual(oid(self.primary, "refs/remotes/origin/direct"), stale_tip)
        self.assertNotIn("No worktree found for branch direct", second.stdout + second.stderr)
        self.assertNotIn("removed verified branch direct", second.stdout + second.stderr)

    def test_branch_only_five_verified_candidates_removed_without_force_advice(self) -> None:
        names = [f"direct-{index}" for index in range(1, 6)]
        stale_tip = self.create_branch_only_disagreement(names[0])
        self.publish_upstream(names[0])
        for name in names[1:]:
            run(self.primary, "git", "branch", name, stale_tip)
            self.publish_upstream(name)
        self.write_records(*(self.merge_record(name) for name in names))
        result = self.cleanup(self.primary)
        for name in names:
            self.assertFalse(self.branch_exists(name))
            self.assertEqual(oid(self.primary, f"refs/remotes/origin/{name}"), stale_tip)
        self.assert_stale_kept()
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 5; worktrees removed: 0; candidates kept: 0",
        )
        self.assertEqual(result.stderr.count("removed verified branch"), 5)
        self.assertNotIn("wt remove -D", result.stdout + result.stderr)
        self.assertNotIn("unmerged changes", result.stdout + result.stderr)

    def test_branch_only_user_retention_keeps_original_tip(self) -> None:
        stale_tip = self.create_branch_only_disagreement()
        self.publish_upstream("direct")
        self.record_merge("direct")
        with self.user_config.open("a", encoding="utf-8") as handle:
            handle.write("[remove]\ndelete-branch = false\n")
        result = self.cleanup(self.primary)
        self.assertEqual(oid(self.primary, "refs/heads/direct"), stale_tip)
        self.assertEqual(oid(self.primary, "refs/remotes/origin/direct"), stale_tip)
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
        )
        self.assertNotIn("removed verified branch", result.stderr)

    def test_branch_only_project_retention_keeps_original_tip(self) -> None:
        stale_tip = self.create_branch_only_disagreement()
        self.publish_upstream("direct")
        self.record_merge("direct")
        with self.user_config.open("a", encoding="utf-8") as handle:
            handle.write(
                "[remove]\ndelete-branch = true\n"
                '[projects."github.com/example/repo"]\nremove.delete-branch = false\n'
            )
        result = self.cleanup(self.primary)
        self.assertEqual(oid(self.primary, "refs/heads/direct"), stale_tip)
        self.assertEqual(oid(self.primary, "refs/remotes/origin/direct"), stale_tip)
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
        )
        self.assertNotIn("removed verified branch", result.stderr)

    def test_branch_only_invocation_uses_json_without_overrides(self) -> None:
        run(self.primary, "git", "branch", "direct", "master")
        self.record_merge("direct")
        args_file = self.root / "wt-args"
        self.executable(
            self.bin_dir / "wt",
            '#!/bin/sh\nprintf "%s\\n" "$@" > "$WT_ARGS_FILE"\nexec "$REAL_WT" "$@"\n',
        )
        self.env["WT_ARGS_FILE"] = str(args_file)
        self.env["REAL_WT"] = shutil.which("wt")
        result = self.cleanup(self.primary)
        self.assertFalse(self.branch_exists("direct"))
        self.assertEqual(
            args_file.read_text(encoding="utf-8").splitlines(),
            ["remove", "--foreground", "--format=json", "--", "direct"],
        )
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 1; worktrees removed: 0; candidates kept: 0",
        )

    def test_linked_invocation_omits_json_format(self) -> None:
        self.fast_forward()
        self.record_merge()
        args_file = self.root / "wt-args"
        self.executable(
            self.bin_dir / "wt",
            '#!/bin/sh\nprintf "%s\\n" "$@" > "$WT_ARGS_FILE"\nexec "$REAL_WT" "$@"\n',
        )
        self.env["WT_ARGS_FILE"] = str(args_file)
        self.env["REAL_WT"] = shutil.which("wt")
        self.cleanup(self.primary)
        self.assert_stale_removed()
        self.assertEqual(
            args_file.read_text(encoding="utf-8").splitlines(),
            ["remove", "--foreground", "--", str(self.linked)],
        )

    def test_linked_candidate_keeps_worktrunk_outcome_in_mixed_run(self) -> None:
        stale_tip = oid(self.primary, "refs/heads/stale")
        run(self.primary, "git", "branch", "direct", stale_tip)
        self.write_records(self.merge_record("stale"), self.merge_record("direct"))
        result = self.cleanup(self.primary)
        self.assertFalse(self.linked.exists())
        self.assertNotIn(str(self.linked), self.registered_worktree_paths())
        self.assertTrue(self.branch_exists("stale"))
        self.assertFalse(self.branch_exists("direct"))
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 1; worktrees removed: 1; candidates kept: 1",
        )

    def test_branch_only_fallback_requires_single_valid_matching_result(self) -> None:
        stale_tip = self.create_branch_only_disagreement()
        base = self.branch_only_result("direct")
        cases = {
            "malformed": "not json",
            "empty": "[]",
            "multiple": json.dumps([base, base]),
            "mismatched": json.dumps([self.branch_only_result("other")]),
            "worktree-kind": json.dumps([{**base, "kind": "worktree"}]),
            "deleted-outcome": json.dumps([{**base, "branch_outcome": "deleted"}]),
            "deferred-outcome": json.dumps([{**base, "branch_outcome": "deferred"}]),
            "not-attempted-outcome": json.dumps([{**base, "branch_outcome": "not_attempted"}]),
            "checked-out-outcome": json.dumps([{**base, "branch_outcome": "retained_checked_out"}]),
            "raced-outcome": json.dumps([{**base, "branch_outcome": "retained_raced"}]),
            "failed-outcome": json.dumps([{**base, "branch_outcome": "retained_failed"}]),
            "reported-checkout": json.dumps([{**base, "branch_checked_out_at": str(self.linked)}]),
            "pruned-entry": json.dumps([{**base, "pruned": True}]),
            "extra-field": json.dumps([{**base, "branch_deleted": False}]),
            "missing-field": json.dumps([
                {key: value for key, value in base.items() if key != "detached_worktree"}
            ]),
            "wrong-detached-type": json.dumps([{**base, "detached_worktree": 1}]),
        }
        for name, payload in cases.items():
            with self.subTest(case=name):
                if self.branch_exists("direct"):
                    run(self.primary, "git", "branch", "-D", "direct")
                run(self.primary, "git", "branch", "direct", stale_tip)
                self.record_merge("direct")
                self.write_fake_wt_json(payload, stderr="wt diagnostic\n")
                result = self.cleanup(self.primary)
                self.assertEqual(oid(self.primary, "refs/heads/direct"), stale_tip)
                self.assertEqual(
                    result.stdout.strip(),
                    "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
                )
                self.assertIn("wt diagnostic", result.stderr)
        with self.subTest(case="failed-command-valid-output"):
            run(self.primary, "git", "branch", "-D", "direct")
            run(self.primary, "git", "branch", "direct", stale_tip)
            self.record_merge("direct")
            self.write_fake_wt_json(json.dumps([base]), returncode=1, stderr="wt failed\n")
            result = self.cleanup(self.primary)
            self.assertEqual(oid(self.primary, "refs/heads/direct"), stale_tip)
            self.assertEqual(
                result.stdout.strip(),
                "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
            )
            self.assertIn("wt failed", result.stderr)

    def test_branch_only_fallback_rechecks_new_checkout(self) -> None:
        stale_tip = self.create_branch_only_disagreement()
        self.record_merge("direct")
        added = self.root / "added direct worktree"
        self.env["FIXTURE_PRIMARY"] = str(self.primary)
        self.env["FIXTURE_ADDED_TREE"] = str(added)
        before_exit = (
            "subprocess.run(('git', '-C', os.environ['FIXTURE_PRIMARY'], 'worktree', "
            "'add', os.environ['FIXTURE_ADDED_TREE'], 'direct'), check=True)"
        )
        self.write_fake_wt_json(
            json.dumps([self.branch_only_result("direct")]), before_exit=before_exit,
        )
        result = self.cleanup(self.primary)
        self.assertEqual(oid(self.primary, "refs/heads/direct"), stale_tip)
        self.assertTrue(added.exists())
        self.assertIn(str(added), self.registered_worktree_paths())
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
        )

    def test_branch_only_fallback_rechecks_reflog(self) -> None:
        stale_tip = self.create_branch_only_disagreement()
        self.record_merge("direct")
        self.env["FIXTURE_PRIMARY"] = str(self.primary)
        self.env["FIXTURE_TIP"] = stale_tip
        before_exit = (
            "subprocess.run(('git', '-C', os.environ['FIXTURE_PRIMARY'], 'branch', "
            "'-D', 'direct'), check=True)\n"
            "subprocess.run(('git', '-C', os.environ['FIXTURE_PRIMARY'], 'branch', "
            "'direct', os.environ['FIXTURE_TIP']), "
            "env={**os.environ, 'GIT_COMMITTER_DATE': '2020-01-03T00:00:00Z'}, check=True)"
        )
        self.write_fake_wt_json(
            json.dumps([self.branch_only_result("direct")]), before_exit=before_exit,
        )
        result = self.cleanup(self.primary)
        self.assertEqual(oid(self.primary, "refs/heads/direct"), stale_tip)
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
        )

    def test_branch_only_fallback_rechecks_operation_holds_ref(self) -> None:
        stale_tip = self.create_branch_only_disagreement()
        self.record_merge("direct")
        common = run(
            self.primary, "git", "rev-parse", "--path-format=absolute", "--git-common-dir"
        ).stdout.strip()
        self.env["FIXTURE_COMMON"] = common
        before_exit = (
            "state = os.path.join(os.environ['FIXTURE_COMMON'], 'rebase-merge')\n"
            "os.makedirs(state, exist_ok=True)\n"
            "with open(os.path.join(state, 'head-name'), 'w', encoding='utf-8') as handle:\n"
            "    handle.write('refs/heads/direct\\n')"
        )
        self.write_fake_wt_json(
            json.dumps([self.branch_only_result("direct")]), before_exit=before_exit,
        )
        result = self.cleanup(self.primary)
        self.assertEqual(oid(self.primary, "refs/heads/direct"), stale_tip)
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
        )

    def test_branch_only_fallback_rechecks_changed_tip(self) -> None:
        stale_tip = self.create_branch_only_disagreement()
        self.record_merge("direct")
        self.env["FIXTURE_PRIMARY"] = str(self.primary)
        self.env["FIXTURE_TIP"] = stale_tip
        before_exit = (
            "tree = subprocess.check_output(('git', '-C', os.environ['FIXTURE_PRIMARY'], "
            "'rev-parse', 'refs/heads/direct^{tree}'), text=True).strip()\n"
            "new_tip = subprocess.check_output(('git', '-C', os.environ['FIXTURE_PRIMARY'], "
            "'commit-tree', tree, '-p', os.environ['FIXTURE_TIP'], '-m', 'raced'), "
            "text=True).strip()\n"
            "subprocess.run(('git', '-C', os.environ['FIXTURE_PRIMARY'], 'update-ref', "
            "'refs/heads/direct', new_tip), check=True)"
        )
        self.write_fake_wt_json(
            json.dumps([self.branch_only_result("direct")]), before_exit=before_exit,
        )
        result = self.cleanup(self.primary)
        new_tip = oid(self.primary, "refs/heads/direct")
        self.assertNotEqual(new_tip, stale_tip)
        self.assertEqual(oid(self.primary, "refs/heads/direct^"), stale_tip)
        self.assertEqual(run(self.primary, "git", "show", "-s", "--format=%s", new_tip).stdout.strip(),
                         "raced")
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
        )

    def test_branch_only_conditional_delete_preserves_raced_tip(self) -> None:
        stale_tip = self.create_branch_only_disagreement()
        self.record_merge("direct")
        marker = self.root / "update-ref-attempts"
        self.env["FIXTURE_PRIMARY"] = str(self.primary)
        self.env["OLD_TIP"] = stale_tip
        self.env["RACE_MARKER"] = str(marker)
        self.env["REAL_GIT"] = shutil.which("git")
        script = r'''#!/usr/bin/env python3
import os, subprocess, sys
real = os.environ["REAL_GIT"]
args = sys.argv[1:]
expected = ["update-ref", "--no-deref", "-d", "refs/heads/direct", os.environ["OLD_TIP"]]
if args == expected:
    marker = os.environ["RACE_MARKER"]
    attempts = 0
    if os.path.exists(marker):
        with open(marker, encoding="utf-8") as handle:
            attempts = sum(1 for _ in handle)
    with open(marker, "a", encoding="utf-8") as handle:
        handle.write("attempt\n")
    if attempts == 0:
        tree = subprocess.check_output(
            [real, "-C", os.environ["FIXTURE_PRIMARY"], "rev-parse", "refs/heads/direct^{tree}"],
            text=True,
        ).strip()
        new_tip = subprocess.check_output(
            [real, "-C", os.environ["FIXTURE_PRIMARY"], "commit-tree", tree,
             "-p", os.environ["OLD_TIP"], "-m", "raced"],
            text=True,
        ).strip()
        subprocess.run(
            [real, "-C", os.environ["FIXTURE_PRIMARY"], "update-ref", "refs/heads/direct", new_tip],
            check=True,
        )
os.execv(real, [real, *args])
'''
        self.executable(self.bin_dir / "git", script)
        result = self.cleanup(self.primary)
        new_tip = oid(self.primary, "refs/heads/direct")
        self.assertNotEqual(new_tip, stale_tip)
        self.assertEqual(oid(self.primary, "refs/heads/direct^"), stale_tip)
        self.assertEqual(run(self.primary, "git", "show", "-s", "--format=%s", new_tip).stdout.strip(),
                         "raced")
        self.assertEqual(marker.read_text(encoding="utf-8").count("attempt"), 1)
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
        )

    def test_branch_only_bad_result_does_not_stop_independent_cleanup(self) -> None:
        stale_tip = self.create_branch_only_disagreement()
        run(self.primary, "git", "branch", "direct-other", stale_tip)
        self.write_records(self.merge_record("direct"), self.merge_record("direct-other"))
        other_result = json.dumps([self.branch_only_result("direct-other")])
        self.executable(
            self.bin_dir / "wt",
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "target = sys.argv[-1]\n"
            "if target == 'direct':\n"
            "    sys.stdout.write('not json')\n"
            "else:\n"
            f"    sys.stdout.write({other_result!r})\n"
            "sys.exit(0)\n",
        )
        result = self.cleanup(self.primary)
        self.assertEqual(oid(self.primary, "refs/heads/direct"), stale_tip)
        self.assertFalse(self.branch_exists("direct-other"))
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 1; worktrees removed: 0; candidates kept: 1",
        )

    def test_branch_only_selector_matching_worktree_path_is_skipped(self) -> None:
        run(self.primary, "git", "branch", "direct", "master")
        self.record_merge("direct")
        original_tip = oid(self.primary, "refs/heads/direct")
        (self.primary / "direct").symlink_to(self.linked)
        result = self.cleanup(self.primary)
        self.assertEqual(oid(self.primary, "refs/heads/direct"), original_tip)
        self.assert_stale_kept()
        self.assertIn(str(self.linked), self.registered_worktree_paths())
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 0; worktrees removed: 0; candidates kept: 1",
        )

    def test_unambiguous_slash_branch_only_ref_is_removed(self) -> None:
        run(self.primary, "git", "branch", "feature/slash", "master")
        self.record_merge("feature/slash")
        result = self.cleanup(self.primary)
        self.assertFalse(self.branch_exists("feature/slash"))
        self.assertEqual(
            result.stdout.strip(),
            "git sync: cleanup: branches removed: 1; worktrees removed: 0; candidates kept: 0",
        )

    def test_branch_lookup_is_batched_and_pages_only_unresolved_aliases(self) -> None:
        self.fast_forward()
        for branch in ("a-wrong", "b-proof", "c-empty"):
            run(self.primary, "git", "branch", branch, "master")
        a_tip = oid(self.primary, "refs/heads/a-wrong")
        b_record = self.merge_record("b-proof", headRefOid=oid(self.primary, "master"))
        a_record = self.merge_record("a-wrong", headRefOid=a_tip)
        wrong_tip = oid(self.primary, "master^")
        self.assertNotEqual(wrong_tip, a_tip)
        wrong = {**a_record, "headRefOid": wrong_tip}
        self.write_responses(
            self.page(b0={"nodes": [wrong], "hasNextPage": True, "endCursor": "cursor-a"},
                      b1={"nodes": [b_record], "hasNextPage": False, "endCursor": None},
                      b2={"nodes": [], "hasNextPage": False, "endCursor": None}),
            self.page(b0={"nodes": [a_record], "hasNextPage": False, "endCursor": None}),
        )
        self.cleanup(self.primary)
        requests = self.requests()
        self.assertEqual(len(requests), 2)
        first = requests[0]["variables"]
        second = requests[1]["variables"]
        self.assertEqual([first[f"branch{i}"] for i in range(3)], ["a-wrong", "b-proof", "c-empty"])
        self.assertEqual(second["branch0"], "a-wrong")
        self.assertEqual(second["cursor0"], "cursor-a")
        self.assertNotIn("branch1", second)
        self.assertNotIn("branch2", second)
        self.assertNotIn("cursor1", second)
        self.assertIn("b0: pullRequests", requests[0]["query"])
        self.assertIn("headRefName: $branch0", requests[0]["query"])
        self.assertEqual(self.rest_requests(), [])

    def test_twenty_one_refs_use_two_fixed_size_batches(self) -> None:
        run(self.primary, "git", "worktree", "remove", "--", str(self.linked))
        run(self.primary, "git", "branch", "-D", "stale")
        branches = [f"branch-{index:02d}" for index in range(20)] + ["feature/slash"]
        for branch in branches:
            run(self.primary, "git", "branch", branch, "master")
        self.cleanup(self.primary)
        requests = self.requests()
        self.assertEqual(len(requests), 2)
        self.assertEqual(len([key for key in requests[0]["variables"] if key.startswith("branch")]), 20)
        self.assertEqual(len([key for key in requests[1]["variables"] if key.startswith("branch")]), 1)
        all_values = [value for request in requests for value in request["variables"].values()]
        self.assertIn("feature/slash", all_values)
        self.assertNotIn("--paginate", requests[0]["query"])

    def test_page_limit_reports_incomplete_without_an_eleventh_request(self) -> None:
        self.write_responses(*[
            self.page(b0={"nodes": [], "hasNextPage": True, "endCursor": f"cursor-{index}"})
            for index in range(10)
        ])
        result = self.cleanup(self.primary)
        self.assertEqual(len(self.requests()), 10)
        self.assertEqual(result.stdout.strip(),
                         "git sync: cleanup: no usable merge proof; branches removed: 0; "
                         "worktrees removed: 0; lookup incomplete")
        self.assert_stale_kept()

    def test_unrepresentable_branch_name_makes_lookup_incomplete(self) -> None:
        run(self.primary, "git", "worktree", "remove", "--", str(self.linked))
        run(self.primary, "git", "branch", "-D", "stale")
        raw_ref = b"refs/heads/invalid-\xff"
        tip = oid(self.primary, "refs/heads/master").encode("ascii")
        subprocess.run([b"git", b"update-ref", raw_ref, tip], cwd=self.primary, env=FIXTURE_ENV, check=True)
        result = self.cleanup(self.primary)
        self.assertEqual(self.requests(), [])
        self.assertEqual(result.stdout.strip(),
                         "git sync: cleanup: no usable merge proof; branches removed: 0; "
                         "worktrees removed: 0; lookup incomplete")
        self.assertEqual(subprocess.run([b"git", b"show-ref", b"--verify", raw_ref],
                                        cwd=self.primary, env=FIXTURE_ENV,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode, 0)

    def test_graphql_partial_errors_fail_closed_and_sanitize_output(self) -> None:
        self.fast_forward()
        valid = self.merge_record()
        response = {"data": {"repository": {"b0": {"nodes": [valid], "pageInfo": {"hasNextPage": False, "endCursor": None}}}},
                    "errors": [{"message": "private detail"}]}
        self.write_responses({"payload": response})
        result = self.cleanup(self.primary)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.count("cleanup skipped"), 1)
        self.assertNotIn("private detail", result.stderr)
        self.assert_stale_kept()
        self.assertEqual(len(self.requests()), 1)

    def test_missing_and_repeated_cursors_fail_without_followup_request(self) -> None:
        for cursor in (None, "repeat"):
            with self.subTest(cursor=cursor):
                self.fast_forward()
                self.write_responses(
                    self.page(b0={"nodes": [], "hasNextPage": True, "endCursor": cursor}),
                    self.page(b0={"nodes": [], "hasNextPage": True, "endCursor": "repeat"}),
                )
                result = self.cleanup(self.primary)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr.count("cleanup skipped"), 1)
                self.assertEqual(len(self.requests()), 1 if cursor is None else 2)
                self.assert_stale_kept()
                self.write_records()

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

    def test_recreated_older_tip_is_not_the_merged_incarnation(self) -> None:
        head = self.create_merged_pr_above_stale()
        self.record_merge(headRefOid=head)
        old_tip = oid(self.linked, "HEAD")
        run(self.primary, "git", "worktree", "remove", "--", str(self.linked))
        run(self.primary, "git", "branch", "-D", "stale")
        run(self.primary, "git", "worktree", "add", "-b", "stale", str(self.linked), old_tip,
            env=dict(FIXTURE_ENV, GIT_COMMITTER_DATE="2020-01-03T00:00:00Z"))
        result = self.sync()
        self.assert_stale_kept()
        self.assertIn("candidates kept: 1", result.stdout)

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

    def test_local_ancestry_proof_removes_stale_tip(self) -> None:
        head = self.create_merged_pr_above_stale()
        self.record_merge(headRefOid=head)
        result = self.cleanup(self.primary)
        self.assertEqual(result.stdout.strip(),
                         "git sync: cleanup: branches removed: 1; worktrees removed: 1; candidates kept: 0")
        self.assert_stale_removed()
        self.assertEqual(self.rest_requests(), [])

    def test_local_ahead_and_divergent_tips_need_no_rest(self) -> None:
        self.fast_forward()
        self.record_merge(headRefOid=oid(self.primary, "refs/heads/stale^"))
        result = self.cleanup(self.primary)
        self.assert_stale_kept()
        self.assertEqual(self.rest_requests(), [])
        self.assertNotIn("lookup incomplete", result.stdout)
        divergent = self.add_divergent_head()
        self.record_merge(headRefOid=divergent)
        result = self.cleanup(self.primary)
        self.assert_stale_kept()
        self.assertEqual(self.rest_requests(), [])
        self.assertNotIn("lookup incomplete", result.stdout)

    def test_missing_head_uses_compare_api(self) -> None:
        self.fast_forward()
        local_tip = oid(self.primary, "refs/heads/stale")
        missing_head = "f" * 40
        self.assertNotEqual(
            run(self.primary, "git", "cat-file", "-e", missing_head, check=False).returncode, 0
        )
        endpoint = f"repos/example/repo/compare/{local_tip}...{missing_head}?per_page=1"
        payload = {
            "status": "ahead", "ahead_by": 1, "behind_by": 0,
            "base_commit": {"sha": local_tip},
            "merge_base_commit": {"sha": local_tip},
            "files": [{"filename": "ignored.txt"}],
            "commits": [{"sha": missing_head}],
        }
        self.write_fixture(records=[self.merge_record(headRefOid=missing_head)],
                           rest={endpoint: {"payload": payload}})
        result = self.cleanup(self.primary)
        self.assert_stale_removed()
        self.assertEqual(result.stdout.strip(),
                         "git sync: cleanup: branches removed: 1; worktrees removed: 1; candidates kept: 0")
        self.assertEqual(self.rest_requests(), [{"method": "GET", "endpoint": endpoint}])

    def test_shallow_boundary_uses_compare_api(self) -> None:
        self.fast_forward()
        head = self.commit_above_stale()
        run(self.primary, "git", "tag", "pr-head", "pr")
        run(self.primary, "git", "branch", "-D", "pr")
        git_dir = Path(run(self.primary, "git", "rev-parse", "--git-dir").stdout.strip())
        shallow = git_dir if git_dir.is_absolute() else self.primary / git_dir
        (shallow / "shallow").write_text(head + "\n", encoding="utf-8")
        self.assertEqual(
            run(self.primary, "git", "rev-parse", "--is-shallow-repository").stdout.strip(), "true"
        )
        local_tip = oid(self.primary, "refs/heads/stale")
        self.assertEqual(
            run(self.primary, "git", "merge-base", "--is-ancestor", local_tip, head,
                check=False).returncode,
            1,
        )
        endpoint = f"repos/example/repo/compare/{local_tip}...{head}?per_page=1"
        payload = {
            "status": "ahead", "ahead_by": 1, "behind_by": 0,
            "base_commit": {"sha": local_tip},
            "merge_base_commit": {"sha": local_tip},
        }
        self.write_fixture(records=[self.merge_record(headRefOid=head)],
                           rest={endpoint: {"payload": payload}})
        self.cleanup(self.primary)
        self.assert_stale_removed()
        self.assertEqual(self.rest_requests(), [{"method": "GET", "endpoint": endpoint}])

    def test_compare_definitive_negative_keeps_branch_without_incomplete(self) -> None:
        self.fast_forward()
        local_tip = oid(self.primary, "refs/heads/stale")
        missing_head = "e" * 40
        endpoint = f"repos/example/repo/compare/{local_tip}...{missing_head}?per_page=1"
        payload = {
            "status": "behind", "ahead_by": 0, "behind_by": 2,
            "base_commit": {"sha": local_tip},
            "merge_base_commit": {"sha": oid(self.primary, "master^")},
        }
        self.write_fixture(records=[self.merge_record(headRefOid=missing_head)],
                           rest={endpoint: {"payload": payload}})
        result = self.cleanup(self.primary)
        self.assert_stale_kept()
        self.assertNotIn("lookup incomplete", result.stdout)
        self.assertEqual(result.stdout.strip(),
                         "git sync: cleanup: no usable merge proof; branches removed: 0; worktrees removed: 0")
        self.assertEqual(self.rest_requests(), [{"method": "GET", "endpoint": endpoint}])

    def test_invalid_compare_evidence_is_incomplete_and_sanitized(self) -> None:
        self.fast_forward()
        local_tip = oid(self.primary, "refs/heads/stale")
        missing_head = "d" * 40
        endpoint = f"repos/example/repo/compare/{local_tip}...{missing_head}?per_page=1"
        older = oid(self.primary, "master^")
        good = {
            "status": "ahead", "ahead_by": 1, "behind_by": 0,
            "base_commit": {"sha": local_tip},
            "merge_base_commit": {"sha": local_tip},
        }
        cases = {
            "wrong-base": {"payload": {**good, "base_commit": {"sha": older}}},
            "boolean-count": {"payload": {**good, "ahead_by": True}},
            "inconsistent-behind": {"payload": {
                "status": "behind", "ahead_by": 0, "behind_by": 2,
                "base_commit": {"sha": local_tip},
                "merge_base_commit": {"sha": local_tip},
            }},
            "malformed-json": {"raw": "not json"},
            "request-failure": {"transport_failure": True},
        }
        for case, scenario in cases.items():
            with self.subTest(case=case):
                run(self.primary, "git", "branch", "-f", "eligible", "master")
                stale_record = self.merge_record("stale", headRefOid=missing_head)
                eligible = self.merge_record("eligible")
                self.write_fixture(records=[stale_record, eligible], rest={endpoint: scenario})
                result = self.cleanup(self.primary)
                self.assertIn("lookup incomplete", result.stdout)
                self.assertFalse(self.branch_exists("eligible"))
                self.assert_stale_kept()
                self.assertEqual(self.rest_requests(), [{"method": "GET", "endpoint": endpoint}])
                self.assertNotIn("private", result.stderr + result.stdout)

    def test_failed_comparison_is_cached_across_pages(self) -> None:
        self.fast_forward()
        local_tip = oid(self.primary, "refs/heads/stale")
        missing_head = "c" * 40
        endpoint = f"repos/example/repo/compare/{local_tip}...{missing_head}?per_page=1"
        record = self.merge_record(headRefOid=missing_head)
        self.write_fixture(
            responses=[
                self.page(b0={"nodes": [record], "hasNextPage": True, "endCursor": "cursor-1"}),
                self.page(b0={"nodes": [record], "hasNextPage": False, "endCursor": None}),
            ],
            rest={endpoint: {"transport_failure": True}},
        )
        result = self.cleanup(self.primary)
        self.assert_stale_kept()
        self.assertIn("lookup incomplete", result.stdout)
        self.assertEqual(len(self.requests()), 2)
        self.assertEqual(self.rest_requests(), [{"method": "GET", "endpoint": endpoint}])

    def test_remote_request_budget_and_later_local_proof(self) -> None:
        self.fast_forward()
        local_tip = oid(self.primary, "refs/heads/stale")
        older = oid(self.primary, "master^")
        heads = [f"{index:040x}" for index in range(1, 12)]
        unresolved = [
            self.merge_record("stale", headRefOid=head,
                              mergedAt=f"2020-01-02T00:00:{index:02d}Z")
            for index, head in enumerate(heads, start=1)
        ]
        rest = {}
        for head in heads:
            endpoint = f"repos/example/repo/compare/{local_tip}...{head}?per_page=1"
            rest[endpoint] = {"payload": {
                "status": "behind", "ahead_by": 0, "behind_by": 1,
                "base_commit": {"sha": local_tip},
                "merge_base_commit": {"sha": older},
            }}
        exact = self.merge_record("stale", mergedAt="2020-01-03T00:00:00Z")
        self.write_fixture(
            responses=[
                self.page(b0={"nodes": unresolved, "hasNextPage": True, "endCursor": "cursor-1"}),
                self.page(b0={"nodes": [exact], "hasNextPage": False, "endCursor": None}),
            ],
            rest=rest,
        )
        result = self.cleanup(self.primary)
        self.assert_stale_removed()
        self.assertIn("lookup incomplete", result.stdout)
        self.assertEqual(len(self.requests()), 2)
        requested = [entry["endpoint"] for entry in self.rest_requests()]
        expected = [
            f"repos/example/repo/compare/{local_tip}...{head}?per_page=1"
            for head in reversed(heads[1:])
        ]
        self.assertEqual(requested, expected)

    def test_ignored_files_do_not_block_removal(self) -> None:
        artifact = self.add_ignored_file()
        self.fast_forward()
        self.record_merge()
        self.assertEqual(run(self.linked, "git", "status", "--porcelain").stdout, "")
        self.sync()
        self.assert_stale_removed()
        self.assertFalse(artifact.exists())

    def test_ignored_files_do_not_block_stale_tip_removal(self) -> None:
        artifact = self.add_ignored_file()
        head = self.create_merged_pr_above_stale()
        self.record_merge(headRefOid=head)
        self.sync()
        self.assert_stale_removed()
        self.assertFalse(artifact.exists())
        self.assertEqual(self.rest_requests(), [])

    def test_ignored_file_does_not_hide_local_changes(self) -> None:
        ignored = self.add_ignored_file()
        self.fast_forward()
        self.record_merge()
        tracked = self.linked / "tracked.txt"
        tracked.write_text("local change\n", encoding="utf-8")
        self.sync()
        self.assert_stale_kept()
        self.assertEqual(tracked.read_text(encoding="utf-8"), "local change\n")
        run(self.linked, "git", "checkout", "--", "tracked.txt")
        untracked = self.linked / "untracked.txt"
        untracked.write_text("new local data\n", encoding="utf-8")
        self.sync()
        self.assert_stale_kept()
        self.assertEqual(untracked.read_text(encoding="utf-8"), "new local data\n")
        self.assertTrue(ignored.exists())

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
