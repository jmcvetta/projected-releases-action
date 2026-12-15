# Contributing

Issues and pull requests are welcome.

```
npm ci
npm run check     # typecheck, build, test
npm run cover     # the same, with coverage
```

`dist/index.mjs` is committed — `npm run check` rebuilds it, so commit it with
your change or CI will fail on a stale bundle.

## Worktree sync

Install [Worktrunk](https://worktrunk.dev/#install), then configure its shell
integration:

```sh
wt config shell install
```

From a linked worktree, run `wt sync`. It switches the calling shell to the
master worktree, pulls remote updates, and prunes stale remote-tracking
references. It removes local branches and linked worktrees only when a merged
GitHub PR and ancestry, reachability and reflog checks prove they are safe to
remove. Worktrunk performs removal, including hooks and refusals; dirty or
protected worktrees remain. Ignored-only files can be deleted with a verified
worktree.
