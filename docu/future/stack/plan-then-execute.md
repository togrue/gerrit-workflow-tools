# Plan the new order, then execute it once

| | |
|--|--|
| **Status** | Not started. A drag in *Local stack* rewrites at once (`POST /stack/rewrite`); on the command line reorder and squash exist only in the todo of `ger rebase` |
| **Today** | [spec/commands/rebase.md](../../spec/commands/rebase.md), [spec/commands/serve.md](../../spec/commands/serve.md) |
| **Depends on** | [rewrite-engine.md](rewrite-engine.md) (*plan* and *simulate*), [undo-and-oplog.md](undo-and-oplog.md) |

## Verbs on the command line

Decided 2026-12-25: `ger move REV --before X` (or `--after X`), `ger squash REV [--into X]` and
`ger drop REV`, each previewed and undoable, usable by an agent. The interactive `ger rebase`
stays for free-form edits.

## Planning in the stack view

Owner, 2026-12-25: a rebase can take time and can end in conflicts, so the order is planned
first and no commit moves while planning.

- Moving, squashing and dropping rows changes a **plan** beside the real stack. The view says that
  it shows a plan and how to leave it.
- While planning, the view marks commits that touch the same files, and commits that would
  conflict in the planned order.
- **Execute** runs the whole plan as one rewrite and one undo step; **Discard** leaves the stack as
  it is.

Open: whether a single move still needs Execute, and what happens to a plan when the stack changes
under it (core refuses a plan made for another head).
