# Conflicts recorded in the commit, resolved later

| | |
|--|--|
| **Status** | Open question (owner, 2026-12-12: "I can imagine handling merge conflicts similar to jj") |
| **Today** | [spec/commands/rebase.md](../../spec/commands/rebase.md): a conflict stops the rebase until it is resolved, skipped or aborted |
| **Depends on** | [rewrite-engine.md](rewrite-engine.md), [undo-and-oplog.md](undo-and-oplog.md) |

Jujutsu never stops a rebase. A commit that conflicts is written with its conflict in it, its
descendants are rebased on top, and the user resolves it whenever they like; the descendants
follow the resolution by themselves.

**What it would give.** A stack rebase always finishes in one go. The user sees every commit that
conflicts at once and picks the order to resolve them in, which fits "rebasing is a stack
operation" better than one stop after another.

**What it costs in git.**

- **Git has no conflicted commit.** ger would either commit the files with markers in them, or
  keep the sides of each conflict in its own refs beside the commit. Both are new state in
  `core/rewrite/` and in the operation log.
- **Everything outside ger sees a normal branch.** `git status`, Source Control, the build and
  plain git commands find marker files and no rebase underway. ger's users run git directly too.
- **Nothing conflicted may leave the machine.** Gerrit cannot hold a conflict. The first
  conflicted commit bounds the ready range, so everything below it can still be pushed
  ([extension/rebase-stage-continue.md § Markers left in a file](../extension/rebase-stage-continue.md#markers-left-in-a-file-open), option B).
- **Descendants are built on a conflicted tree.** Their own conflicts can pile up, and change or
  vanish once the parent is resolved, so every resolution restacks what is above it
  ([sync-and-restack.md](sync-and-restack.md)).
- **A conflicted commit cannot be tested** while it is checked out.

**A smaller step that keeps git's model.** The engine's *simulate* already finds a conflict in the
object store before anything runs. Reporting every commit that would conflict, not only the
first, lets the view show them all up front; each is then resolved as a stop, in order.
