# Operation log and `ger undo`

| | |
|--|--|
| **Status** | Not started. `.git/ger/` holds the attention cursor, the review state and the agent holds, no operation log |
| **Today** | `POST /stack/undo` ([spec/commands/serve.md](../../spec/commands/serve.md)): only the rewrite just made, only from the extension |
| **Depends on** | [rewrite-engine.md](rewrite-engine.md) (the *record* step) |

Every apply appends `{op, old head, new head, Change-Id → old/new sha}` to an operation log
under `.git/ger/`. Any rewrite, from the CLI or the extension (reorder, rebase, edit, reword),
is then one step back:

- `ger undo` takes back the last rewrite; `ger oplog` lists them.
- `/stack/undo` becomes a reader of the log. Edit and reword are recorded too.
- Undo, the extension's "follow the change by Change-Id", and the attention cursor
  ([ADR-0009](../../adr/0009-attention-cursor-is-change-id-walk-state.md)) all read the same
  old → new map.

The stack view's permanent undo, and with it drop, squash and skip without a question
([extension/stack-view.md](../extension/stack-view.md)), is backed by this log.
