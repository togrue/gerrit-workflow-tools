# `ger push` reports missing Change-Ids

| | |
|--|--|
| **Status** | Not started. `ger push` adds the missing ones to the branch before its preview and takes them back when the push is not sent (`_ChangeIds` in `cli/commands/push.py`); `--dry-run` cannot, so its output contradicts itself |
| **Today** | [spec/commands/push.md](../../spec/commands/push.md), [spec/commands/sha-change-id.md](../../spec/commands/sha-change-id.md) |

Decided by the owner, 2026-12-25: Change-Ids are the git hook's to create.

- `ger push` changes no commit. It says clearly which commits have no Change-Id, holds them back,
  and names `ger change-id --fix`. Fixing them is a separate operation the user starts.
- `ger log` and `GET /stack` show such a commit as held back (`adds_change_id` goes).
- `--dry-run` then prints what the push would do, with no special case.

**Possible addition:** offer to install a `commit-msg` hook when the repository has none. Only an
offer; ger never installs one by itself.

**Later, if ger is to do much more by itself and has earned that trust:** build the commits with
their Change-Ids in the object store, push those, and move the branch once Gerrit accepted them.
