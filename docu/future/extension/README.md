# Extension: where the VS Code views should go

Today: [vscode/README.md](../../../vscode/README.md) (what the extension does),
[flows.md § Extension command parity](../../flows.md#extension-command-parity),
[spec/commands/serve.md](../../spec/commands/serve.md) (the contract it reads).

First written 2026-11-24 as the extension vision, from the open issues, the
[target architecture](../architecture/target.md), the [stack topics](../stack/README.md), a
hands-on walk through one review and rework cycle (2026-11-25), and a look at what comparable
tools do. It extrapolates one step past what the issues decide, and says where it does. Split
into topics 2026-12-07. The owner's notes on a screenshot walk through reworking a three-commit
chain (2026-12-12) went into the topics they concern, marked with that date.

The extension work written against it on the experimental branch was **not merged**; it is to
be redone on the Review chains webview (#148). One lesson from that round: **rows mark a commit
or change that needs work with an icon or marker, not with text** (not even a "needs work"
label, and never a list of attention reasons). The reasons go in the tooltip or the Change view.

| Topic | Status | What |
|-------|--------|------|
| [background-commands.md](background-commands.md) | Not started | No view action types into the terminal: ger runs in the background, its output in the `ger` output channel |
| [views-one-model.md](views-one-model.md) | Partial | One selection model and one look for the three views; fewer, shorter details per row; the same colours in both lists; a short Change view headline |
| [change-view-room.md](change-view-room.md) | Not started | The Change view in the editor area; the side bar folds to it while you work on a change; *Review chains* as an editor page |
| [rebase-stage-continue.md](rebase-stage-continue.md) | Partial | Stage and Continue during a rebase; a conflict stop like an edit stop, Skip in the menu, stale diff tabs closed; the commit message at an edit stop |
| [comments.md](comments.md) | Partial | A comment box and navigation with fewer keystrokes; counts instead of a list; resolve without opening; a comment's type changeable before it is published |
| [small-fixes.md](small-fixes.md) | Partial | Reviewers at a glance, collapsed views remembered, CI reload and parsed logs, no bell for your own actions |
| [stack-view.md](stack-view.md) | Partial | What users expect from *Local stack*: permanent undo, no modal for what can be undone, keyboard moves |
| [push-from-views.md](push-from-views.md) | Not started | A push page in the editor area: preview, reviewers and abandon per commit, one confirmation; *Push up to here* |
| [commit-diff.md](commit-diff.md) | Not started | Edit the commit as its diff, fresh edits brighter; the combined diff of a change with its comments |
| [vote-from-views.md](vote-from-views.md) | Partial | Vote and publish the drafts from the views; submit a chain |
| [review-loop.md](review-loop.md) | Not started | A review as one mode: started from the Change view, in place by default, walked with Next, voted from the view |
| [next-walk.md](next-walk.md) | Not started | One key through what needs you: comment chains, CI findings, unreviewed files, the next change |
| [files-seen.md](files-seen.md) | Partial | "3 / 4 files seen" from Gerrit's per-file *reviewed* flag |
| [chain-overview.md](chain-overview.md) | Not started | A whole chain in one editor tab: its hunks with their comments and CI findings |
| [rework-loop.md](rework-loop.md) | Partial | Edit the commit or fix from the top, absorb from the views, *Fix on top* as a reply |
| [checks-at-stops.md](checks-at-stops.md) | Not started | A test command run at a stop, a check recommended where a break is likely |
| [review-assistant.md](review-assistant.md) | Not started | An agent's summary and file order per patchset; its findings as draft comments |
| [show-the-command.md](show-the-command.md) | Not started | Each action's tooltip names the `ger` line it runs |

## The yardstick

From issue 137: *human effort is the expensive part: every saved click or minute counts. Every
switch between changes, files, views or tools costs more than the click itself.* A feature is
judged by the **context switches it removes**, not by what it adds.

## What it should feel like

**For an author.** The side bar is the work list and the editor is where the work happens. The
**local stack** says in icons what each commit needs and what the next push will cost. Editing a
commit, staging, rewording, continuing a rebase and pushing never leave the Gerrit views or the
editor. No view action types into the terminal: ger runs in the background and writes to the
`ger` output channel (owner, 2026-12-12).

**For a reviewer.** A chain opens from *To review*, the diff shows what is new since the last
review, one key walks to the next thing that needs an answer, the answer is written in place, and
the review ends with a vote and the drafts published from the same place. The browser is not
needed to finish a review.

## Principles

1. **Count context switches.** Every action is reachable from where its state is shown.
2. **One key for the next thing that needs me**: across unresolved comment chains, CI findings
   and the members of a chain.
3. **The editor is where work happens; the side bar is a list.** Comments, diffs and the actions
   on them stay in one place.
4. **Icons at a glance, words in the tooltip.** Fewer, shorter details per row, and no line that
   only repeats another. Every label shown has a purpose and, where it can, an action (a
   change-id copies on click); a label with neither is noise.
5. **Undo instead of confirm.** A dialog is kept for what leaves the machine: a push, a vote, a
   published comment.
6. **Say it before the button is pressed.** Every state a command would refuse is visible in the
   view first, in ger's own words.
7. **Every capability is served by core and has a command.** The extension holds no Gerrit logic;
   what it can do, `ger` can do, and the tooltip can name the command.
8. **Every action answers.** After a click the user sees what happened and what is next, as each
   command ends with its outcome and a `next:` line.
9. **The agent prepares, the human decides and sends.**
10. **A limit shows only in the uncommon case.** What git, the editor or Gerrit cannot do sits
    behind one fallback, so the common case stays simple. When the user does hit a limit, they
    are told what happened, what state things are in now and what their options are. Nobody is
    left guessing the state.

## The questions every screen answers

The standard an extension change is reviewed against. Agreed on 2026-11-26.

1. Does the screen say which mode I am in and how to get out?
2. Is there exactly one obvious next step, with its name on it?
3. Can I see how much is left?
4. Is every state shown by more than colour?
5. Does every action answer within a moment, and say what happened?
6. Can I undo it, and if not, was I asked first?
7. If I am interrupted now, do I come back to the same place?
8. When a limit is hit, am I told the state and my options?

Three cautions that come with them:

- A mode hides what is outside it. One line stays for "something else needs you", without
  pulling the user out.
- A result may be shown before it is confirmed only for what stays on the machine, such as a
  draft. A push or a vote reads "sending" until Gerrit has answered.
- One primary action must not hide the others: the alternatives are listed in words beside it.

## Order

- **First, from the owner's notes of 2026-12-12:** [background-commands.md](background-commands.md)
  (everything else that runs ger builds on it), then the stage button and the conflict stop in
  [rebase-stage-continue.md](rebase-stage-continue.md), and [push-from-views.md](push-from-views.md).
- **Near, decided in the issues:** [views-one-model.md](views-one-model.md),
  [change-view-room.md](change-view-room.md), [rebase-stage-continue.md](rebase-stage-continue.md),
  [comments.md](comments.md), [small-fixes.md](small-fixes.md).
- **Next, the consequence of those decisions:** [commit-diff.md](commit-diff.md),
  [vote-from-views.md](vote-from-views.md), [review-loop.md](review-loop.md),
  [next-walk.md](next-walk.md),
  [chain-overview.md](chain-overview.md), [stack-view.md](stack-view.md) (undo for every
  rewrite), [show-the-command.md](show-the-command.md).
- **From the walk of the two loops, not decided:** [files-seen.md](files-seen.md),
  [rework-loop.md](rework-loop.md), [checks-at-stops.md](checks-at-stops.md),
  [review-assistant.md](review-assistant.md).
- **Later, named only, beyond what the issues state; each needs its own decision:**
  agent-suggested review order (137, in [review-assistant.md](review-assistant.md)), delegation
  of comments to an agent in the views (114), absorb and split from the stack view
  ([stack/absorb-split-insert.md](../stack/absorb-split-insert.md)), a sync button
  ([stack/sync-and-restack.md](../stack/sync-and-restack.md)), single-key bindings in the
  views, publishing to the marketplaces and a dev container (87, 88, 48).

## What was looked at elsewhere

Rated against the yardstick; the full notes are not kept.

**Worth taking**

- An operation log with one-step undo (Jujutsu, git-branchless, Sapling, lazygit): the
  precondition for removing confirmations.
- Absorb (Sapling, git-absorb): the fastest way to address comments spread over a chain.
- Sync that drops merged commits and skips a conflicting stack instead of stopping (Graphite,
  git-branchless).
- A queue split by whose move it is (Gerrit's *Your turn* and attention set, Graphite's inbox).
- Rebase-only changes left out of a patchset comparison (Gerrit).
- Gerrit's words for states users already know: *Done*, *Ack*, *Not current*, *Submittable*.
- The command behind every button (Sapling's ISL).

**Not for this audience**

- Virtual branches (GitButler): state is no longer visible at a glance.
- Generated descriptions and automatic conflict resolution: output that must be reviewed again.
- An editor or a prompt per item (`repo upload`, guided traversals): a step per item.
- Gerrit's web edit mode and server-side *apply fix*: the local commit goes stale.
- A confirmation on every action: the opposite of undo first.
