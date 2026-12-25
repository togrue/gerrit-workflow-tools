# Operation log and `ger undo`

| | |
|--|--|
| **Status** | Partial: the log, `ger undo` and `ger oplog` exist. The extension still undoes only the rewrite just made |
| **Today** | [spec/commands/undo.md](../../spec/commands/undo.md), `POST /stack/undo` ([spec/commands/serve.md](../../spec/commands/serve.md)) |
| **Depends on** | [rewrite-engine.md](rewrite-engine.md) (the old → new map) |

Left to do:

- `/stack/undo` becomes a reader of the log, so the stack view's permanent undo
  ([extension/stack-view.md](../extension/stack-view.md)) works after a reload and for a rewrite made in a
  terminal. Drop, squash and skip then need no question.
- Undo, the extension's "follow the change by Change-Id", and the attention cursor
  ([ADR-0009](../../adr/0009-attention-cursor-is-change-id-walk-state.md)) all read the same
  old → new map.
- A rebase finished with `git rebase --continue` is not logged; `git commit --amend` is not either.
- Open: how many operations to keep. It is 100 over all branches (`KEPT` in `core/rewrite/_operations.py`);
  each one keeps the commits it replaced alive, and `git log --all` shows them.
