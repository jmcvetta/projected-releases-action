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
BATCH_SIZE = 20
PAGE_SIZE = 100
MAX_PAGES_PER_BRANCH = 10
MAX_REMOTE_REQUESTS_PER_BRANCH = 10
REMOTE_COMPARE_TIMEOUT = 15
BRANCH_ONLY_RESULT_FIELDS = frozenset((
    "kind", "branch", "pruned", "branch_outcome",
    "branch_checked_out_at", "detached_worktree",
))
GITHUB_URL = re.compile(
    r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)"
    r"([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+?)(?:\.git)?/?"
)
GIT_ENV = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
               GIT_GRAFT_FILE=os.devnull, GIT_OPTIONAL_LOCKS="0")


def command(*args, cwd=None, env=None, timeout=None):
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=timeout)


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


MERGE_FIELDS = (
    "headRefName headRefOid isCrossRepository mergeCommit { oid } baseRefName mergedAt"
)


def validate_merge_record(record, oid_length):
    if not isinstance(record, dict):
        raise ValueError("invalid GitHub merged PR response")
    name, base, fork = record.get("headRefName"), record.get("baseRefName"), record.get("isCrossRepository")
    head_oid, merge_commit, timestamp = (
        record.get("headRefOid"), record.get("mergeCommit"), record.get("mergedAt")
    )
    if (not isinstance(name, str) or not name or not isinstance(base, str)
            or not isinstance(fork, bool) or not isinstance(head_oid, str)
            or not isinstance(merge_commit, dict) or not isinstance(merge_commit.get("oid"), str)
            or not isinstance(timestamp, str)):
        raise ValueError("invalid GitHub merged PR response")
    try:
        head, merge = head_oid.encode("ascii"), merge_commit["oid"].encode("ascii")
        if not full_oid(head, oid_length) or not full_oid(merge, oid_length):
            raise ValueError
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", timestamp):
            raise ValueError
        merged_at = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("invalid GitHub merged PR response") from error
    return name, head, merge, base, fork, int(merged_at.timestamp())


def graphql_page(repository, branches, oid_length):
    owner, name = repository.split("/", 1)
    declarations, selections = [], []
    for alias, (_, _, branch, cursor, _) in branches.items():
        declarations.extend((f"$branch{alias}: String!", f"$cursor{alias}: String"))
        selections.append(
            f"b{alias}: pullRequests(headRefName: $branch{alias}, baseRefName: \"master\", "
            f"states: [MERGED], first: {PAGE_SIZE}, after: $cursor{alias}, "
            "orderBy: {field: CREATED_AT, direction: DESC}) { "
            "pageInfo { hasNextPage endCursor } nodes { " + MERGE_FIELDS + " } }"
        )
    query = (
        "query($owner: String!, $name: String!, " + ", ".join(declarations)
        + ") { repository(owner: $owner, name: $name) { " + " ".join(selections) + " } }"
    )
    args = ["api", "graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}"]
    for alias, (_, _, branch, cursor, _) in branches.items():
        args.extend(("-f", f"branch{alias}={branch}"))
        if cursor is not None:
            args.extend(("-f", f"cursor{alias}={cursor}"))
    result = command("gh", *args, env=dict(os.environ, GH_HOST="github.com"))
    if result.returncode:
        raise RuntimeError("GitHub merged PR lookup failed")
    try:
        payload = json.loads(result.stdout)
        if not isinstance(payload, dict):
            raise ValueError
        if "errors" in payload and (not isinstance(payload["errors"], list) or payload["errors"]):
            raise ValueError
        data = payload.get("data")
        repository_data = data.get("repository") if isinstance(data, dict) else None
        if not isinstance(repository_data, dict):
            raise ValueError
        pages = {}
        for alias in branches:
            connection = repository_data.get(f"b{alias}")
            if not isinstance(connection, dict):
                raise ValueError
            nodes, page_info = connection.get("nodes"), connection.get("pageInfo")
            if not isinstance(nodes, list) or not isinstance(page_info, dict):
                raise ValueError
            has_next, cursor = page_info.get("hasNextPage"), page_info.get("endCursor")
            if not isinstance(has_next, bool) or (cursor is not None and not isinstance(cursor, str)):
                raise ValueError
            parsed = [validate_merge_record(node, oid_length) for node in nodes]
            pages[alias] = (parsed, has_next, cursor)
        return pages
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError("invalid GitHub merged PR response") from error


def compare_ancestry(repository, tip, head, oid_length):
    endpoint = (
        f"repos/{repository}/compare/{tip.decode('ascii')}...{head.decode('ascii')}?per_page=1"
    )
    try:
        result = command(
            "gh", "api", "--method", "GET", endpoint,
            env=dict(os.environ, GH_HOST="github.com"),
            timeout=REMOTE_COMPARE_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode:
        return None
    try:
        payload = json.loads(result.stdout)
        if not isinstance(payload, dict):
            return None
        status = payload.get("status")
        ahead = payload.get("ahead_by")
        behind = payload.get("behind_by")
        base_commit = payload.get("base_commit")
        merge_base_commit = payload.get("merge_base_commit")
        if (not isinstance(status, str)
                or type(ahead) is not int or type(behind) is not int
                or ahead < 0 or behind < 0
                or not isinstance(base_commit, dict)
                or not isinstance(merge_base_commit, dict)):
            return None
        base_sha = base_commit.get("sha")
        merge_sha = merge_base_commit.get("sha")
        if base_sha != tip.decode("ascii") or not isinstance(merge_sha, str):
            return None
        try:
            merge_oid = merge_sha.encode("ascii")
        except UnicodeEncodeError:
            return None
        if not full_oid(merge_oid, oid_length):
            return None
        if status == "ahead":
            return True if ahead > 0 and behind == 0 and merge_oid == tip else None
        if status == "behind":
            return False if ahead == 0 and behind > 0 and merge_oid != tip else None
        if status == "diverged":
            return False if ahead > 0 and behind > 0 and merge_oid != tip else None
        return None
    except (TypeError, ValueError):
        return None


def merge_records(repository, branches, local, upstream, oid_length):
    eligible, incomplete = [], False
    for ref, tip in branches.items():
        try:
            branch = ref[len(HEADS):].decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            incomplete = True
            continue
        eligible.append((ref, tip, branch))
    remote_cache = {}
    remote_requests = {}
    shallow_state = []

    def shallow_check():
        if not shallow_state:
            result = git("rev-parse", "--is-shallow-repository")
            if result.returncode == 0 and result.stdout == b"false\n":
                shallow_state.append("false")
            elif result.returncode == 0 and result.stdout == b"true\n":
                shallow_state.append("true")
            else:
                shallow_state.append("unknown")
        return shallow_state[0]

    def ancestry_proof(tip, head):
        if head == tip:
            return True
        result = git("merge-base", "--is-ancestor", tip, head)
        if result.returncode == 0:
            return True
        if result.returncode != 1:
            return None
        return False if shallow_check() == "false" else None

    def remote_proof(ref, tip, head):
        key = (tip, head)
        if key in remote_cache:
            return remote_cache[key]
        if remote_requests.get(ref, 0) >= MAX_REMOTE_REQUESTS_PER_BRANCH:
            return None
        remote_requests[ref] = remote_requests.get(ref, 0) + 1
        outcome = compare_ancestry(repository, tip, head, oid_length)
        remote_cache[key] = outcome
        return outcome

    proofs = {}
    for start in range(0, len(eligible), BATCH_SIZE):
        original_batch = eligible[start:start + BATCH_SIZE]
        active = {
            str(index): (ref, tip, branch, None, 1)
            for index, (ref, tip, branch) in enumerate(original_batch)
        }
        used_cursors = {alias: set() for alias in active}
        while active:
            pages = graphql_page(repository, active, oid_length)
            next_active = {}
            for alias, (ref, tip, branch, _, page_number) in active.items():
                records, has_next, end_cursor = pages[alias]
                candidates = [
                    (merged_at, head)
                    for record_name, head, merge, base, fork, merged_at in records
                    if (record_name == branch and base == "master" and not fork
                        and merge_reachable(merge, local, upstream))
                ]
                proof_time = None
                unresolved = []
                for merged_at, head in candidates:
                    verdict = ancestry_proof(tip, head)
                    if verdict is True:
                        proof_time = merged_at if proof_time is None else max(proof_time, merged_at)
                    elif verdict is None:
                        unresolved.append((merged_at, head))
                for merged_at, head in sorted(unresolved, key=lambda item: item[0], reverse=True):
                    if proof_time is not None and merged_at <= proof_time:
                        break
                    verdict = remote_proof(ref, tip, head)
                    if verdict is True:
                        proof_time = merged_at
                        break
                    if verdict is None:
                        incomplete = True
                if proof_time is not None:
                    proofs[ref] = proof_time
                    continue
                if not has_next:
                    continue
                if not end_cursor or end_cursor in used_cursors[alias]:
                    raise ValueError("invalid GitHub merged PR response")
                used_cursors[alias].add(end_cursor)
                if page_number >= MAX_PAGES_PER_BRANCH:
                    incomplete = True
                    continue
                next_active[alias] = (ref, tip, branch, end_cursor, page_number + 1)
            active = next_active
    return proofs, incomplete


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
                 "--untracked-files=all", "--ignore-submodules=none", cwd=path)
    return status.returncode == 0 and not status.stdout


def branch_selector_is_unambiguous(target, records):
    # Worktrunk resolves shortcuts and registered worktree paths before a
    # branch-only ref.
    if not target or target in ("@", "-", "^"):
        return False
    try:
        candidate = Path(target).resolve(strict=False)
        return all(
            candidate != Path(os.fsdecode(record[b"worktree"])).resolve(strict=False)
            for record in records
        )
    except (OSError, RuntimeError, ValueError):
        return False


def branch_only_result_authorizes_fallback(stdout, branch):
    try:
        records = json.loads(stdout)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return False
    if not isinstance(records, list) or len(records) != 1:
        return False
    record = records[0]
    if not isinstance(record, dict) or set(record) != BRANCH_ONLY_RESULT_FIELDS:
        return False
    detached = record["detached_worktree"]
    return (
        record["kind"] == "branch_only"
        and record["branch"] == branch
        and type(record["pruned"]) is bool
        and record["pruned"] is False
        and record["branch_outcome"] == "retained_unmerged"
        and record["branch_checked_out_at"] is None
        and (detached is None or (isinstance(detached, str) and bool(detached)))
    )


def local_ref_absent(ref):
    try:
        remaining_ref = git("for-each-ref", "--format=%(refname)", "--", ref)
    except OSError:
        return False
    return (remaining_ref.returncode == 0 and not remaining_ref.stderr
            and not remaining_ref.stdout)


def delete_verified_branch_only(common, ref, tip, observed_time, target):
    try:
        records = worktrees()
        if (associated_tree(records, ref, tip) is not None
                or not branch_selector_is_unambiguous(target, records)
                or operation_holds_ref(common, ref)
                or not same_incarnation(ref, tip, observed_time)):
            return False
    except (OSError, RuntimeError, ValueError):
        return False
    try:
        deletion = git("update-ref", "--no-deref", "-d", ref, tip)
    except OSError:
        return False
    return deletion.returncode == 0 and local_ref_absent(ref)


def relay_diagnostic(data):
    if not data:
        return
    try:
        sys.stderr.buffer.write(data)
        sys.stderr.buffer.flush()
    except (AttributeError, OSError, ValueError):
        pass


def remove_branch(common, ref, tip, observed_time):
    try:
        tree = associated_tree(worktrees(), ref, tip)
    except (OSError, RuntimeError, ValueError):
        return False, False
    if tree is False:
        return False, False
    raw_path = None
    if tree is not None:
        raw_path = tree[b"worktree"]
        path = os.fsdecode(raw_path)
        try:
            if not clean_worktree(path, common):
                return False, False
        except (OSError, RuntimeError, ValueError):
            return False, False
        target = path
    else:
        target = os.fsdecode(ref[len(HEADS):])
    try:
        fresh = worktrees()
        if (associated_tree(fresh, ref, tip) != tree or operation_holds_ref(common, ref)
                or not same_incarnation(ref, tip, observed_time)
                or (tree is not None and not clean_worktree(path, common))
                or (tree is None and not branch_selector_is_unambiguous(target, fresh))):
            return False, False
    except (OSError, RuntimeError, ValueError):
        return False, False
    result = None
    try:
        if tree is None:
            result = subprocess.run(
                ("wt", "remove", "--foreground", "--format=json", "--", target),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        else:
            subprocess.run(("wt", "remove", "--foreground", "--", target))
    except OSError:
        return False, False
    worktree_removed = False
    if raw_path is not None:
        try:
            remaining = worktrees()
        except (OSError, RuntimeError, ValueError):
            remaining = None
        if remaining is not None and all(
                record.get(b"worktree") != raw_path for record in remaining):
            worktree_removed = True
    fallback_authorized = False
    if tree is None:
        fallback_authorized = (
            result.returncode == 0
            and branch_only_result_authorizes_fallback(result.stdout, target)
        )
        if fallback_authorized:
            delete_verified_branch_only(common, ref, tip, observed_time, target)
    branch_removed = local_ref_absent(ref)
    if tree is None:
        if fallback_authorized and branch_removed:
            try:
                print(f"git sync: cleanup: removed verified branch {target}", file=sys.stderr)
            except (OSError, ValueError):
                pass
        else:
            relay_diagnostic(result.stderr)
    return branch_removed, worktree_removed


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        repository, local, upstream = master_commits()
        branches = local_branches(len(local))
        if not branches:
            print("git sync: cleanup: no eligible local branches")
            return
        proofs, incomplete = merge_records(repository, branches, local, upstream, len(local))
        if not proofs:
            summary = ("git sync: cleanup: no usable merge proof; branches removed: 0; "
                       "worktrees removed: 0")
            if incomplete:
                summary += "; lookup incomplete"
            print(summary)
            return
        common = Path(os.fsdecode(read_git("rev-parse", "--path-format=absolute", "--git-common-dir").removesuffix(b"\n")))
        branches_removed = worktrees_removed = 0
        for ref, merged_at in proofs.items():
            tip = branches[ref]
            try:
                observed_time = reflog_time(ref, tip)
                if observed_time is not None and observed_time < merged_at:
                    branch_removed, worktree_removed = remove_branch(common, ref, tip, observed_time)
                    branches_removed += branch_removed
                    worktrees_removed += worktree_removed
            except (OSError, RuntimeError, ValueError):
                continue
        summary = (f"git sync: cleanup: branches removed: {branches_removed}; "
                   f"worktrees removed: {worktrees_removed}; "
                   f"candidates kept: {len(proofs) - branches_removed}")
        if incomplete:
            summary += "; lookup incomplete"
        print(summary)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"git sync: cleanup skipped: {error}", file=sys.stderr)


if __name__ == "__main__":
    main()
