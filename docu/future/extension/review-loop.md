# The review loop in the views

| | |
|--|--|
| **Status** | Not started. Today a review starts from a hover icon on a *Review chains* row, opens a review worktree in a second window by default (`ger.reviewCheckout`), shows the reviewed commits in *Local stack* as if they were yours, and ends with `ger review --vote` in a terminal |
| **Today** | [vscode/README.md](../../../vscode/README.md), [spec/commands/review.md](../../spec/commands/review.md), [Configuration.md](../../Configuration.md) (`ger.reviewCheckout`) |
| **Depends on** | [vote-from-views.md](vote-from-views.md), [next-walk.md](next-walk.md) |

Decided 2026-12-15 from a walk through reviewing a five-change chain in VS Code (the owner voted
on the findings). The aim: a review is one mode, visibly entered and left, walked change by
change without the terminal.

## Start

- **To review comes first** in *Review chains* whenever it has anything, with *Outgoing*
  collapsed. A reviewer should not scroll past their own chains to find what waits for them.
- **A primary "Review" button in the Change view** of a change that waits for you, not only a
  hover icon on the row.

## Where the review is checked out

`ger.reviewCheckout` stays configurable. The extension's default is **in place** (`branch`):
the editor keeps its language support and index (a second window means indexing a C++ code base
again), and submodules stay where they are. The worktree remains the choice for someone who
reviews while their own work is uncommitted. When the worktree is used, this window says so (a
review banner with *Open window* and *Leave*), so it is never blind to an open review.

## While reviewing

- **Local stack shows the review, not the reviewed commits as your stack**: one banner, "Reviewing
  610 · 2 of 5", with *Previous*, *Next* and *Leave*. The reviewed change is read-only: no
  *Edit Commit Here*, the message is plain text, the patchset picker says *PS 1*, not a local
  sha.
- **The status bar shows the review** ("Reviewing 610 · 2 drafts"), not the headline about your
  own changes.
- **Hints speak to the reviewer.** On someone else's change, drafts are published with your vote
  ([vote-from-views.md](vote-from-views.md)), never "with the push".
- **Next and Previous** move along the chain; after a vote, the answer offers the next change
  ("Review next: 611"). It does not move on by itself.
- Notifications are short enough not to be cut off; what the banner already says is not
  repeated in a notification.

## Progress and leaving

- A change you voted on carries a marker in *Review chains* (a check mark or dimmed row; no
  "you: 3/5" text). The count lives in the review banner.
- *Leave* keeps the files you opened. Closing the review's tabs is an opt-in setting, like
  closing stale diffs at *Continue* ([rebase-stage-continue.md](rebase-stage-continue.md)).
