# Inbox watermark and `--since-last`

| | |
|--|--|
| **Status** | Not started. The extension remembers what you have seen (`ger.markSeen`) in VS Code only (`vscode/src/model.ts`) |
| **Today** | [spec/commands/inbox.md](../../spec/commands/inbox.md) |

What you have seen becomes a watermark kept by core, so `ger inbox` can show what is new and
`ger.markSeen` gets a CLI equivalent.

The watermark is kept per `(host, section, query fingerprint)`: the last run time plus the chain
keys reported then. It drives `--since-last`. `ger inbox --forget` resets it.

**Not cache.** The Gerrit cache is discardable by contract (`ger cache clear`). Losing a
watermark instead causes a burst of false "new" notifications, so it lives in **state**, not
cache:

```
$XDG_STATE_HOME/ger/<host>/inbox-state.json      (fallback ~/.local/state)
```

`ger cache clear` must not touch it.

Decide first: the chain key and a quiet flag ([inbox-sections.md](inbox-sections.md#open-questions)).
