# Review: the inbox, comments and replies

Today: [spec/commands/inbox.md](../../spec/commands/inbox.md),
[spec/commands/review.md](../../spec/commands/review.md),
[spec/commands/comment.md](../../spec/commands/comment.md),
[spec/commands/reply.md](../../spec/commands/reply.md), and
[ADR-0010](../../adr/0010-local-comments-live-in-a-git-ref.md) for where local comments live.

| Topic | Status | What |
|-------|--------|------|
| [inbox-watermark.md](inbox-watermark.md) | Not started | What is new since you last looked, `--since-last` and friends |
| [inbox-sections.md](inbox-sections.md) | Not started | A shorter default output, a "waiting on others" section, more options, chain keys, checking out a whole chain |
| [guided-reply.md](guided-reply.md) | Not started | `ger reply` walks the open chains; `ger edit` lists them at each stop |
| [drafts.md](drafts.md) | Partial | Drafts-to-publish refinements, uploading local drafts, a local-draft count in `ger log` |
| [orphaned-comments.md](orphaned-comments.md) | Not started | Local comments that lost their commit, usually after a squash |
| [assign.md](assign.md) | Not started | `ger assign`: change metadata without a new patchset |
