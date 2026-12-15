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
# stale remote-tracking references. Remove a local branch or linked worktree
# only when a merged PR and ancestry, reachability and reflog checks prove it;
# Worktrunk owns removal and keeps dirty or protected work.
__git_sync_run:
	git pull
	git fetch --prune
	python3 scripts/git-sync-cleanup.py

check-git-sync:
	python3 scripts/check-git-sync.py
