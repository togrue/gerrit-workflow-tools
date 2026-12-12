# Comments with fewer keystrokes

| | |
|--|--|
| **Status** | Partial. Done: one draft per chain (a reply to a chain with your draft changes that draft), Save / Cancel / Resolved in every reply box, Esc steps back and closes, `Alt+F9` / `Shift+Alt+F9` walk the unresolved chains across files (`vscode/src/comments.ts`) |
| **Today** | [vscode/README.md](../../../vscode/README.md) (*Change* → Comments, New comments), [spec/commands/comment.md](../../spec/commands/comment.md), [spec/commands/reply.md](../../spec/commands/reply.md) |

Issues 133, 134 and 46. The loop to make cheap: **jump to a thread, read it, answer, jump to
the next one**, without the mouse.

## The comment box (133)

- The chain's state and its actions in one footer row, as on Gerrit: a labelled *Resolved /
  Unresolved* toggle on the left, **Reply, Quote, Ack, Done** on the right. *Ack* and *Done*
  are one-click replies that resolve, with keyboard shortcuts.
- A draft is always editable: no read-only state, no pencil. *Reply* on a chain with your draft
  puts the cursor into it; *Ack* and *Done* change its text and state. `Ctrl+Enter` saves and
  leaves it editable; `Ctrl+Shift+Enter` saves and resolves. Delete lives on the draft and is
  undone instead of confirmed.
- Local drafts and notes can be marked resolved instead of only deleted.
- Opening or jumping to a chain puts the cursor into the reply field; *Up* in an empty field
  edits your last draft. The header could say "2 of 3 unresolved" with arrows, and the walk
  could go across the chain, not only the change.

## Navigation (134)

- Every comment in the Change view offers the same actions, not only the one being edited.
- Consider VS Code's own **Comments** panel for the list, instead of a cramped section.
- A click on the comment count of a *Local stack* row goes straight to that change's comments.
- An edited (unpublished) comment looks different in the gutter, at least in colour.

## A comment's type before it is published (46)

Until it is published, a comment's type can change: a private note becomes a draft on Gerrit and
back, from the type shown in the comment, without cluttering it. To settle: which transitions
(note ↔ local draft ↔ Gerrit draft), whether a Gerrit draft turned back into a note is deleted
there, and the `ger comment` flag for it (`tests/test_parity.py`). Core changes the type, so the
command and the view share it. Related:
`ger comment --promote` in [review/drafts.md](../review/drafts.md).
