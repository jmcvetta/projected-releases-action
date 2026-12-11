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
# stale remote-tracking references. Remove only clean, unlocked worktrees and
# branches with exact merge evidence; skip cleanup when evidence is unavailable.
__git_sync_run:
	git pull
	git fetch --prune
	python3 scripts/git-sync-cleanup.py

check-git-sync:
	python3 scripts/check-git-sync.py
