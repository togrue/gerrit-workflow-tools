# Missing Change-Ids: more help

| | |
|--|--|
| **Status** | Open question. Decided 2026-12-25 and shipped: Change-Ids are the git hook's to create; `ger push` changes no commit and names `ger change-id --fix` |
| **Today** | [spec/commands/push.md](../../spec/commands/push.md), [spec/commands/sha-change-id.md](../../spec/commands/sha-change-id.md) |

- **Offer the hook.** `ger` could offer to install a `commit-msg` hook when the repository has
  none. Only an offer; ger never installs one by itself.
- **Fix them from the extension.** The stack view shows such commits as held back, but the fix is a
  terminal command. It needs an endpoint
  ([extension/background-commands.md](../extension/background-commands.md)).
- **Later, if ger is to do much more by itself and has earned that trust:** build the commits with
  their Change-Ids in the object store, push those, and move the branch once Gerrit accepted them.
