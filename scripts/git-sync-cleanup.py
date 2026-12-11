#!/usr/bin/env python3
"""Remove local branches only with exact, reachable GitHub merge evidence."""

import json
import re
import subprocess
import sys


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def repository() -> str:
    upstream = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "master@{upstream}")
    remote = git("config", "--get", "branch.master.remote")
    merge = git("config", "--get", "branch.master.merge")
    if not remote or remote == "." or merge != "refs/heads/master" or upstream != f"{remote}/master":
        raise ValueError("master has no trusted remote master upstream")
    url = git("config", "--get", f"remote.{remote}.url")
    match = re.fullmatch(r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?", url)
    if not match:
        raise ValueError("master upstream is not a GitHub repository")
    return match.group(1)


def worktrees() -> dict[str, tuple[str, bool]]:
    raw = subprocess.check_output(["git", "worktree", "list", "--porcelain", "-z"])
    result = {}
    for index, record in enumerate(raw.split(b"\0\0")):
        fields = record.split(b"\0")
        values = {field.partition(b" ")[0]: field.partition(b" ")[2] for field in fields if field}
        branch = values.get(b"branch", b"")
        if branch.startswith(b"refs/heads/"):
            result[branch[len(b"refs/heads/"):].decode()] = (
                values[b"worktree"].decode(), index == 0 or b"locked" in values
            )
    return result


def main() -> None:
    try:
        repo = repository()
        output = subprocess.check_output([
            "gh", "pr", "list", "--repo", repo, "--state", "merged", "--base", "master",
            "--limit", "1000", "--json", "headRefName,headRefOid,isCrossRepository,mergeCommit,baseRefName",
        ], text=True)
        records = json.loads(output)
        if not isinstance(records, list):
            raise ValueError("invalid pull request response")
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        print(f"Sync cleanup skipped: merge evidence unavailable ({error})", file=sys.stderr)
        return

    master = git("rev-parse", "refs/heads/master")
    candidates = set()
    for record in records:
        if not isinstance(record, dict):
            continue
        merge = record.get("mergeCommit")
        if (record.get("baseRefName") != "master" or record.get("isCrossRepository") is not False
                or not isinstance(merge, dict)):
            continue
        branch, tip, commit = record.get("headRefName"), record.get("headRefOid"), merge.get("oid")
        if not all(isinstance(value, str) and value for value in (branch, tip, commit)):
            continue
        if subprocess.run(["git", "merge-base", "--is-ancestor", commit, master],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            candidates.add((branch, tip))

    for branch, tip in candidates:
        if branch == "master":
            continue
        ref = f"refs/heads/{branch}"
        try:
            if git("rev-parse", "--verify", ref) != tip:
                continue
            tree = worktrees().get(branch)
            if tree:
                path, protected = tree
                if protected or subprocess.check_output([
                    "git", "-C", path, "status", "--porcelain", "-z", "--untracked-files=all", "--ignored"
                ]):
                    continue
                if git("rev-parse", "--verify", ref) != tip or worktrees().get(branch) != tree:
                    continue
                if subprocess.run(["git", "worktree", "remove", path]).returncode:
                    continue
            if git("rev-parse", "--verify", ref) == tip and branch not in worktrees():
                subprocess.run(["git", "branch", "-D", "--", branch], check=False)
        except subprocess.CalledProcessError:
            continue


if __name__ == "__main__":
    main()
