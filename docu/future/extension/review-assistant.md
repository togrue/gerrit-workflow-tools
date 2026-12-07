# Review assistant: summary, file order, findings as drafts

| | |
|--|--|
| **Status** | Not started. A reviewer's suggested edit is shown in the comment, not applied; *Hand to Agent…* gives an agent a read-only brief of someone else's change (`vscode/src/agent.ts`) |
| **Today** | [vscode/README.md](../../../vscode/README.md) (*Change* → Comments, *Hand to Agent*), [spec/commands/review.md](../../spec/commands/review.md) |

Today, on `dev`: *Review Change* opens the change in the review worktree in a new window → the
Change view lists its files → comment in place, with the language server working → `ger review
--vote` in a terminal → `ger review --next`. Nothing says which file matters or in which order
to read.

## Summary and file order per patchset (137)

One agent call per patchset, cached by commit: three to five summary bullets, a risk line with
its reason, and a **file order with one line per file**. Shown above the commit message; the
files list and the [chain overview](chain-overview.md) follow it. Hunks are not reordered
across files: a hunk away from its file is harder to judge, and "have I seen everything" loses
its answer.

## Findings as draft comments (114)

The agent's findings arrive as draft comments with suggested edits, which the reviewer accepts
or discards; suggested edits stay text in a fence (what Gerrit's own UI reads). The agent
prepares; the human decides and sends.
