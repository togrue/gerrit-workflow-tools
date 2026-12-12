# Service speed without a model in memory

| | |
|--|--|
| **Status** | Partial, see each section. Snapshots checked against their files are done for settings ([ADR-0015](../../adr/0015-serve-keeps-settings-while-their-files-are-unchanged.md)); `GET /activity` and `GET /file` already run off the request lock |
| **Today** | [spec/commands/serve.md](../../spec/commands/serve.md) |

`ger serve` keeps no model in memory ([ADR-0014](../../adr/0014-memos-live-on-the-run.md)); it
gets faster through the following.

## Memos keyed by object id

Merge results, diffs and trees for given SHAs could be memoised for the life of the service, so
repeated previews (`/stack/moves` after an undo) are close to free.

Caveat: attributes and merge drivers can change a merge result with no object id changing (see
the note at the top of `core/rewrite/upstream_moved.py`), so a merge memo needs a key that covers them,
or must be dropped. The extension already asks `/stack/moves` again only when HEAD changed.

## Reads off the request lock

`ger serve` serialises every request except `GET /activity` and `GET /file` (`UNLOCKED_ROUTES`
in `server/api.py`; `/file` reads one object by its id), and drops a queued GET whose caller
left. A slow read, such as a long preview or a CI log, still blocks a quick one. More reads on
immutable inputs can run outside the lock; writes stay serialised. The steps there are in
[serve-concurrent-requests.md](serve-concurrent-requests.md).

## A "stack changed" event from the service

Today the extension watches HEAD, the branches, the remote-tracking branches, `packed-refs`
and the rebase state itself (`vscode/src/gitWatch.ts`, `vscode/src/repoWatcher.ts`), and the service's `/activity` carries only Gerrit's event stream. A
service-side watch would push "stack changed" to every client, not only VS Code.
