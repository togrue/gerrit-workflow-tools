# One `ger publish`

| | |
|--|--|
| **Status** | Not started |
| **Today** | [spec/commands/reply.md](../../spec/commands/reply.md), [spec/commands/review.md](../../spec/commands/review.md), [spec/commands/push.md](../../spec/commands/push.md) |

Drafts and votes go out with `ger push --publish-comments`, `ger reply --publish` and
`ger review --vote`, each with its own flags.

Decided 2026-12-25: `ger publish [CHANGE | --chain] [--vote X] [-m MSG]` sends drafts, votes and
a message. `ger push` still offers the drafts on the changes it updates.
`ger reply --publish` and `ger review --vote` first point to the new command, then go.

It is one core operation, the one the extension's vote uses
([extension/vote-from-views.md](../extension/vote-from-views.md)) and the one an agent's request
is queued from ([agents/publish-queue.md](../agents/publish-queue.md)).
