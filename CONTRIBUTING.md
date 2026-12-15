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
references. Cleanup selects branches only when a merged GitHub PR and
ancestry, reachability and reflog checks prove they are safe to remove.
Worktrunk handles linked worktree removal, including hooks, retention and
refusals; dirty or protected worktrees remain. For a verified branch with no
linked worktree, sync asks Worktrunk first and deletes the local ref only after
a valid `retained_unmerged` result, fresh safety checks and a conditional
ref-tip check. Configured retention, uncertain results, moved tips and remote
refs are unaffected. Ignored-only files can be deleted with a verified
worktree.
