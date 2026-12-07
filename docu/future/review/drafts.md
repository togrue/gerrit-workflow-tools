# Drafts: attention refinements, upload and count

| | |
|--|--|
| **Status** | Not started. The `drafts-to-publish` reason ships (`core/attention/reasons.py`). Local drafts and notes are written and kept (`core/comments/local_store.py`, `ger comment --local` / `--note`); nothing uploads or counts them. Done and removed from here: the attention for chains your Gerrit drafts answer (`drafts-to-publish` in `core/attention/reasons.py`, passed by the attention walk) |
| **Today** | [spec/commands/comment.md](../../spec/commands/comment.md), [spec/commands/reply.md](../../spec/commands/reply.md), [spec/commands/push.md](../../spec/commands/push.md), [spec/commands/log.md](../../spec/commands/log.md) (`drafts-to-publish`) |

## Drafts-to-publish: the refinements not built

`drafts-to-publish` ships as a reason that `ger log` reports and the attention walk passes. The
original design differs from it in three ways:

- The comments token `com` turns **blue** in `ger log` and `ger show` when every unresolved
  chain has a draft that resolves it. Today the hint is dim gray text.
- Only drafts that *resolve* their chain count; a chain with no resolving draft keeps
  `unresolved-comments`, so the commit stays in the walk. Today any draft of yours counts.
- When Gerrit cannot be asked, `ger log` and `ger show` say drafts were not checked and keep
  `unresolved-comments`; they do not guess.

## Uploading local drafts

`ger push` maps each local draft onto the commit it pushes and creates it as a Gerrit draft on
the new patchset. It records the Gerrit draft id so a second push updates instead of
duplicating. Whether the draft is then published follows the `ger reply` publish-with-push
rules, `GER_NO_PUBLISH` included. `ger comment --upload` does the same without a push. A note is
never uploaded; `ger comment --promote ID` turns it into a local draft. `ger review --vote` then
also sends local drafts.

## Local-draft count in `ger log`

`ger log` shows a count of local drafts per commit next to the comment token.
