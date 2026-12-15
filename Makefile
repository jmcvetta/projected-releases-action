#===============================================================================
#
# Makefile
#
#===============================================================================

SHELL := /bin/bash
.SHELLFLAGS := -o pipefail -c

.PHONY: __git_sync_run check-git-sync

# __git_sync_run: implementation for the `wt sync` alias, which switches to
# master's worktree before invoking this target. Pull remote updates and prune
# stale remote-tracking references. Cleanup requires merged-PR, ancestry,
# reachability and reflog proof. Worktrunk handles linked worktrees; for a
# branch-only candidate, delete only after its retained_unmerged result and
# fresh checks confirm the original ref is still safe.
__git_sync_run:
	git pull
	git fetch --prune
	python3 scripts/git-sync-cleanup.py

check-git-sync:
	python3 scripts/check-git-sync.py
