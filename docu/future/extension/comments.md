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

## Answer in the thread (decided 2026-12-15)

From the review walk ([review-loop.md](review-loop.md)):

- **No quick input at the top of the window** for a reply or a file comment. *Reply* moves to
  the thread and focuses its reply box; a file comment opens a thread box like a line comment.
- **The comment box says little**: placeholder "Reply…" in a thread, "Write a comment…" in a new
  one; **Save Draft** and Cancel, with *Private Note* in a "…" menu. What each kind is goes in the
  tooltip.
- **Comment on the file you are in.** In an in-place review the working-tree file is the
  reviewed version, so *Add Comment* works there, and in the file `Alt+F9` opens.
- `Alt+F9` does not open the Comments panel by itself; the thread is already shown inline.
- **Your own published comments are not work for you.** On someone else's change, an unresolved
  comment of yours waiting on the author gets its own marker (hollow or grey), not the one for
  comments that need your answer.

## Navigation (134)

- Every comment in the Change view offers the same actions, not only the one being edited.
- Consider VS Code's own **Comments** panel for the list, instead of a cramped section.
- A click on the comment count of a *Local stack* row goes straight to that change's comments.
- An edited (unpublished) comment looks different in the gutter, at least in colour.

## Counts instead of a list

Owner, 2026-12-12. The Change view does not list every comment of the change: it shows how
many are unresolved and how many resolved, each with Gerrit's colour (a yellow comment icon for
unresolved, a grey one for resolved), next to the change's state. A click on the counts, or on
the comment count of a *Local stack* row, opens VS Code's **Comments** panel and the
[combined diff of the change](commit-diff.md#the-combined-diff-of-the-change), focused on the
comments.

## Resolving without opening the comment

Owner, 2026-12-12. The Comments panel highlights the comment nearest the cursor, so its text is
readable without opening the thread in the editor. From there one action resolves it:
`Ctrl+.` on the line, or a right-click on the comment icon in the gutter → *Done* / *Ack*.

## How a thread looks

From the walk of 2026-12-12:

- The reply box says **Reply…**, not "Comment on the shown change".
- The resolved toggle sits where the hand already is after typing the reply, for the mouse and
  the keyboard alike, not at the far right of the thread's header (see the footer row in
  [the comment box](#the-comment-box-133)).
- Gerrit's colours: yellow for unresolved, grey for resolved.
- A thread with your unpublished reply shows a **blue speech bubble**, not a pencil.
- The actions on a comment row say what they do: the three icons there today (reply as draft,
  reply Done, keep for me) were not recognisable.

## A comment's type before it is published (46)

Until it is published, a comment's type can change: a private note becomes a draft on Gerrit and
back, from the type shown in the comment, without cluttering it. To settle: which transitions
(note ↔ local draft ↔ Gerrit draft), whether a Gerrit draft turned back into a note is deleted
there, and the `ger comment` flag for it (`tests/test_parity.py`). Core changes the type, so the
command and the view share it. Related:
`ger comment --promote` in [review/drafts.md](../review/drafts.md).
