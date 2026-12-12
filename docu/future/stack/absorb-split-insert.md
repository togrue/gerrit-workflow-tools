# Absorb, split, insert

| | |
|--|--|
| **Status** | Not started (insert: partial) |
| **Today** | [spec/commands/fix.md](../../spec/commands/fix.md), [spec/commands/edit.md](../../spec/commands/edit.md) |
| **Depends on** | [rewrite-engine.md](rewrite-engine.md) |

## Absorb

Route working-tree hunks into the stack commit that last touched those lines (as fixups, or
folded immediately). The fastest way to address review comments across a chain, for people and
for the agent runbook. Built on blame per hunk + apply.

A hunk goes to its commit only when it folds in cleanly and the commits above still replay: the
fold check `ger fix` already runs before it makes a fixup (`fixup_fold_conflict` in
`core/rewrite/preview.py`). The hunks that fail it stay in the working tree and are listed with
the reason. No target to name, no fixup rows. The extension's side of it is in
[extension/rework-loop.md](../extension/rework-loop.md).

## Split a commit

Choose files or hunks for a new commit below; the Change-Id stays with the part you pick. Plan
step `split`. Only the `RebaseStop.SPLIT` stop reason exists today (`core/rewrite/rebase_state.py`).

## Insert a commit at a position

"New commit below this one" from the stack view: an `edit` stop on the parent. Today *Edit
Commit Here* (`ger edit`) stops on the commit itself; there is no stop on its parent.
