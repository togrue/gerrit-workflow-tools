# Inbox: more sections, options and open questions

| | |
|--|--|
| **Status** | Not started; the default output is decided, the rest are open questions |
| **Today** | [spec/commands/inbox.md](../../spec/commands/inbox.md) |

## What a bare `ger inbox` prints

Decided 2026-12-25: *To review* in full, then only the outgoing chains that need you, then one line
that counts the rest (`16 more waiting on others (--outgoing)`). The chain key is the hyperlink; the
URL gets its own line only where the terminal shows no hyperlinks.

## A "waiting on others" section

Your own open chains are shown by `ger inbox --outgoing`, ordered by what needs you first
(`load_inbox` in `core/review/inbox.py`); *To review* already tells chains that wait on their
author from those that are your turn (`InboxSection.waiting_on_author`). A separate section for
your own chains that wait on someone else (reviewers, CI) is the part left.

## More options

`--watch`, `--sort`, `--query`, and the watermark's `--since-last` and `--forget`
([inbox-watermark.md](inbox-watermark.md)).

## Open questions

- **`-q` / quiet.** A cron notifier would want a quiet flag. Either add `-q` to `ger inbox` or
  promote it to `cli/common.py` (or `cli/args.py`) for all commands. Decide with `--since-last`.
- **Chain key stability.** Today's key, `host~project~top change number`
  (`core/review/chain.py`), is readable, but the top changes when someone adds a commit on top. Keying on the chain *base* is more stable. Decide
  before the watermark format is written.
- **Checking a whole chain out from an inbox entry.** `ger review` with a review worktree and
  `--next`/`--prev` exists. Materialising a whole chain from an inbox entry is the part left.
  `ger inbox --json` already carries project, branch and top change number; confirm no extra
  field is needed before freezing the schema.
