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
# stale remote-tracking references. Local branches and linked worktrees are
# preserved; remove them separately with an explicit cleanup command.
__git_sync_run:
	git pull
	git fetch --prune

check-git-sync:
	python3 scripts/check-git-sync.py
