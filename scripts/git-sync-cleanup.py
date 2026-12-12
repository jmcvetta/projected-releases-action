#!/usr/bin/env python3
"""Remove local work only when a merged GitHub PR proves its branch incarnation."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys


HEADS = b"refs/heads/"
MASTER = HEADS + b"master"
GITHUB_URL = re.compile(
    r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)"
    r"([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+?)(?:\.git)?/?"
)
GIT_ENV = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
               GIT_GRAFT_FILE=os.devnull, GIT_OPTIONAL_LOCKS="0")


def command(*args, cwd=None, env=None):
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True)


def git(*args, cwd=None):
    return command("git", *args, cwd=cwd, env=GIT_ENV)


def read_git(*args, cwd=None):
    result = git(*args, cwd=cwd)
    if result.returncode:
        raise RuntimeError(f"Git {args[0]} failed")
    return result.stdout


def config(key):
    values = read_git("config", "--null", "--get-all", key).split(b"\0")
    if len(values) != 2 or not values[0] or values[1]:
        raise ValueError(f"expected one value for {key}")
    return os.fsdecode(values[0])


def full_oid(value, length):
    return len(value) == length and re.fullmatch(rb"[0-9a-f]+", value) is not None


def master_commits():
    if read_git("symbolic-ref", "--quiet", "HEAD") != MASTER + b"\n":
        raise ValueError("cleanup requires the master worktree")
    remote = config("branch.master.remote")
    if remote == "." or config("branch.master.merge") != "refs/heads/master":
        raise ValueError("master does not track a remote master")
    match = GITHUB_URL.fullmatch(config(f"remote.{remote}.url"))
    if not match or match[1].split("/", 1)[1] in (".", ".."):
        raise ValueError("master upstream is not a recognized GitHub repository")
    local = read_git("rev-parse", "--verify", "refs/heads/master^{commit}").rstrip(b"\n")
    upstream = read_git("rev-parse", "--verify", "@{upstream}^{commit}").rstrip(b"\n")
    if len(local) not in (40, 64) or not all(full_oid(oid, len(local)) for oid in (local, upstream)):
        raise ValueError("invalid master commit identity")
    return match[1], local, upstream


def local_branches(oid_length):
    branches = {}
    output = read_git("for-each-ref", "--format=%(refname)%00%(objectname)%00%(symref)", "refs/heads")
    for entry in output.split(b"\n")[:-1]:
        ref, tip, target = entry.split(b"\0")
        if ref.startswith(HEADS) and ref != MASTER and not target and full_oid(tip, oid_length):
            branches[ref] = tip
    return branches


def merge_records(repository, oid_length):
    fields = "headRefName,headRefOid,isCrossRepository,mergeCommit,baseRefName,mergedAt"
    result = command("gh", "pr", "list", "--repo", repository, "--state", "merged",
                     "--base", "master", "--limit", "1000", "--json", fields,
                     env=dict(os.environ, GH_HOST="github.com"))
    if result.returncode:
        raise RuntimeError("GitHub merged PR lookup failed")
    try:
        records = json.loads(result.stdout)
        if not isinstance(records, list) or len(records) > 1000:
            raise ValueError
        for record in records:
            name, base, fork = record["headRefName"], record["baseRefName"], record["isCrossRepository"]
            if not isinstance(name, str) or not name or not isinstance(base, str) or not isinstance(fork, bool):
                raise ValueError
            head = record["headRefOid"].encode("ascii")
            merge = record["mergeCommit"]["oid"].encode("ascii")
            if not full_oid(head, oid_length) or not full_oid(merge, oid_length):
                raise ValueError
            timestamp = record["mergedAt"]
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", timestamp):
                raise ValueError
            merged_at = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if base == "master" and not fork:
                yield HEADS + name.encode("utf-8"), head, merge, int(merged_at.timestamp())
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError("invalid GitHub merged PR response") from error


def merge_reachable(merge, local, upstream):
    kind = git("cat-file", "-t", merge)
    return kind.returncode == 0 and kind.stdout == b"commit\n" and all(
        git("merge-base", "--is-ancestor", merge, base).returncode == 0
        for base in dict.fromkeys((local, upstream))
    )


def reflog_time(ref, tip):
    result = git("reflog", "show", "-1", "--date=unix", "--format=%H%x00%gD", ref, "--")
    if result.returncode:
        return None
    match = re.fullmatch(tip + b"\0" + re.escape(ref) + rb"@\{([0-9]{1,20})\}\n", result.stdout)
    return int(match[1]) if match else None


def same_incarnation(ref, tip, observed_time):
    # --verify uses the exact full ref name; symrefs are never candidates.
    symbolic = git("symbolic-ref", "--quiet", "--no-recurse", ref)
    if symbolic.returncode != 1:
        return False
    current = git("show-ref", "--verify", "--hash", ref)
    return (current.returncode == 0 and current.stdout == tip + b"\n"
            and reflog_time(ref, tip) == observed_time)


def worktrees():
    output = read_git("worktree", "list", "--porcelain", "-z")
    if not output.endswith(b"\0\0"):
        raise ValueError("invalid Git worktree registration")
    records = []
    for record in output[:-2].split(b"\0\0"):
        fields = [field.partition(b" ") for field in record.split(b"\0")]
        if fields[0][0] != b"worktree" or not os.path.isabs(fields[0][2]):
            raise ValueError("invalid Git worktree path")
        records.append({key: value for key, _, value in fields})
    return records


def associated_tree(records, ref, tip):
    attached = [tree for tree in records if tree.get(b"branch") == ref]
    if not attached:
        return None
    tree = attached[0]
    if (len(attached) != 1 or tree is records[0] or tree.get(b"HEAD") != tip
            or any(flag in tree for flag in (b"locked", b"prunable", b"detached", b"bare"))):
        return False
    return tree


def read_state(directory, name):
    try:
        return (directory / name).read_bytes()
    except FileNotFoundError:
        return b""


def operation_holds_ref(common, ref):
    # Git branch also protects refs named by detached rebase/bisect state and
    # refs queued by rebase --update-refs. Read the registered admin dirs so a
    # missing or moved worktree directory does not hide that state.
    registered = common / "worktrees"
    try:
        linked = list(registered.iterdir())
    except FileNotFoundError:
        linked = []
    for directory in (common, *linked):
        if not directory.is_dir():
            continue
        for state in ("rebase-apply", "rebase-merge"):
            if (directory / state).is_dir():
                head = read_state(directory, f"{state}/head-name").strip()
                if head == ref or (not head and not (directory / state / "applying").exists()):
                    return True
        bisect = read_state(directory, "BISECT_START").strip()
        if bisect in (ref, ref[len(HEADS):]):
            return True
        updates = read_state(directory, "rebase-merge/update-refs").splitlines()
        if ref in updates[::3] or len(updates) % 3:
            return True
    return False


def clean_worktree(path, common):
    location = git("rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel", cwd=path)
    expected = os.fsencode(common) + b"\n" + os.fsencode(path) + b"\n"
    if location.returncode or location.stdout != expected:
        return False
    directory = Path(os.fsdecode(read_git("rev-parse", "--absolute-git-dir", cwd=path).removesuffix(b"\n")))
    if any((directory / marker).exists() for marker in (
        "rebase-apply", "rebase-merge", "BISECT_START", "MERGE_HEAD", "CHERRY_PICK_HEAD",
        "REVERT_HEAD", "sequencer", "index.lock", "HEAD.lock",
    )):
        return False
    index = git("ls-files", "-v", "-z", cwd=path)
    # Status can hide changes to assume-unchanged or skip-worktree files.
    if index.returncode or any(entry[:1] == b"S" or entry[:1].islower()
                               for entry in index.stdout.split(b"\0")):
        return False
    status = git("-c", "core.fsmonitor=false", "status", "--porcelain=v1", "-z",
                 "--untracked-files=all", "--ignored", "--ignore-submodules=none", cwd=path)
    return status.returncode == 0 and not status.stdout


def remove_branch(common, ref, tip, observed_time):
    tree = associated_tree(worktrees(), ref, tip)
    if tree is False:
        return
    if tree is not None:
        path = os.fsdecode(tree[b"worktree"])
        if not clean_worktree(path, common):
            return
        if (associated_tree(worktrees(), ref, tip) != tree or operation_holds_ref(common, ref)
                or not same_incarnation(ref, tip, observed_time) or not clean_worktree(path, common)):
            return
        if git("worktree", "remove", "--", path).returncode:
            return
    if (associated_tree(worktrees(), ref, tip) is not None or operation_holds_ref(common, ref)
            or not same_incarnation(ref, tip, observed_time)):
        return
    # Only the expected-old-tip comparison is atomic. The worktree checks and
    # reflog reads cannot exclude other clients changing state between calls.
    if git("update-ref", "--no-deref", "-d", ref, tip).returncode:
        print(f"git sync: could not remove branch {os.fsdecode(ref[len(HEADS):])}", file=sys.stderr)


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        repository, local, upstream = master_commits()
        branches = local_branches(len(local))
        if not branches:
            return
        latest_merges = {}
        for ref, tip, merge, merged_at in merge_records(repository, len(local)):
            if (branches.get(ref) == tip and merged_at > latest_merges.get(ref, -1)
                    and merge_reachable(merge, local, upstream)):
                latest_merges[ref] = merged_at
        if latest_merges:
            common = Path(os.fsdecode(read_git("rev-parse", "--path-format=absolute", "--git-common-dir").removesuffix(b"\n")))
            for ref, merged_at in latest_merges.items():
                tip = branches[ref]
                observed_time = reflog_time(ref, tip)
                if observed_time is not None and observed_time < merged_at:
                    remove_branch(common, ref, tip, observed_time)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"git sync: cleanup skipped: {error}", file=sys.stderr)


if __name__ == "__main__":
    main()
