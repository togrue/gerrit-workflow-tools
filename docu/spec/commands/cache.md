# `ger cache`

| | |
|--|--|
| **Status** | Implemented |
| **Module** | `src/gerrit_workflow_tools/cli/commands/cache.py` |
| **Requires** | `ger.webUrl` (host key for cache path) |

Inspect or clear the **local SQLite Gerrit API cache** (`core/gerrit/cache/store.py`) and the **CI content** store beside it (`core/ci/store.py`).

Use global **`ger --refresh`** to bypass cache for one command invocation. `ger cache` runs outside a git repository too.

---

## Usage

```
ger cache [<subcommand>]
```

Without a subcommand, `ger cache` is `ger cache info`.

| Subcommand | Action |
|------------|--------|
| `info` | Print host, cache path, the host's scripts directory, row counts (changes, comments, checks), CI content entries |
| `clear` | Delete cached payloads and CI content for this Gerrit host |

---

## See also

- [architecture.md](../../architecture.md#8-cache-and-refresh)
- [`ger fetch-api`](fetch-api.md)
