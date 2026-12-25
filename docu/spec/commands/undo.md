# `ger undo` / `ger oplog`

| | |
|--|--|
| **Status** | Implemented |
| **Module** | `src/gerrit_workflow_tools/cli/commands/undo.py` |
| **Requires** | Git; nothing is asked of Gerrit |

Take back a rewrite ger made of the local stack, and list them.

---

## `ger undo`

```
ger undo
```

Puts the checked-out branch back where it was before the last rewrite ger made of it, and says so on
stderr:

```text
undone: reword "parser: tokenize numbers"; feature is back at 60181642f
to redo it: git reset --keep 9c1e2f0ab
```

Run again, it takes back the rewrite before that one.

- **What it covers:** every rewrite of a local stack by ger: `ger rebase`, `ger edit`, `ger reword`, a
  drop, `ger fix --fold`, `ger change-id --fix`, and the reorder, squash, drop and reword of the VS Code
  extension. A rebase that stopped on the way is one operation, logged when ger finishes it
  (`ger rebase --continue`, `--skip`, `ger edit -n`); one you finish with `git rebase --continue` is not logged.
- **Uncommitted changes stay.** Where the undo would overwrite one, it refuses and nothing changes.
- **Commits made since are never dropped.** The undo is refused, exiting non-zero, when the branch is not
  where a logged rewrite left it. The message names the last rewrite and the commit it started from.
- **Refused** during a rebase or `git am`, and on a detached `HEAD`.
- **Gerrit is not touched.** After a push, the next `ger push` uploads the commits as they are after the undo.

## `ger oplog`

```
ger oplog [--json | --ai]
```

The branch's **operation log**, newest first; `*` marks the rewrite `ger undo` takes back:

```text
*   2m  60181642f → 9c1e2f0ab  reword "parser: tokenize numbers"
    1h  4be0d7710 → 60181642f  reorder
```

`--json`: `{"branch", "operations": [{"what", "branch", "old_head", "new_head", "when", "undoable"}]}`, `when`
in seconds since the epoch.

## Where the log is

In git, one ref per operation under `refs/ger/oplog/`, on a commit whose parents are the head before and
after. So `git gc` keeps the replaced commits for as long as the operation is logged, and every worktree of
the repository sees the same log. The newest 100 operations are kept, over all branches; older ones are
dropped as new ones are logged. `git log --all` shows these commits too;
`git log --exclude='refs/ger/*' --all` leaves them out.

---

## Exit codes

`0` when the command completed, non-zero when something went wrong ([exit-codes.md](../exit-codes.md)):
nothing to undo is non-zero, an empty log is `0`.
