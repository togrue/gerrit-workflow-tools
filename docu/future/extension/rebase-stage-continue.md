# Stage and Continue during a rebase; the message at an edit stop

| | |
|--|--|
| **Status** | Partial, see each section. Done: Continue / Abort / Skip on the *Local stack* banner and in the Change view, saving editor-only edits first when asked (`vscode/src/rebase.ts`, `vscode/src/staleDiffs.ts`); the commit you stand on diffs against the real file (43) |
| **Today** | [vscode/README.md](../../../vscode/README.md) (*Local stack*, during a rebase), [spec/commands/rebase.md](../../spec/commands/rebase.md) |

Issues 132 and 131.

## Stage, then Continue (132)

Today the files are staged in a terminal (`git add`) before Continue; `ger rebase --continue`
refuses over unstaged changes and says which (`unstaged_refusal` in
`core/rewrite/rebase_next_step.py`). Core already tells what an edit stop holds that Continue
amends in from what it would not, a submodule's state left out (`stop_changes` in
`core/rewrite/rebase_state.py`).

- **Continue amends what changed since the stop.** Stage, by default, only what changed since
  the rebase stopped at the commit, by explicit paths.
- **Never `git add -u`:** it stages the gitlinks of submodules whose work tree was not updated to
  the commit at the stop, which silently reverts the commit's submodule bump. A rebase does not
  update submodules, so the work tree looks changed even where nobody touched them.
- **Before Continue, an overview** of the files and how many lines each changed, with a way to
  cancel. Not a detour through VS Code's Source Control view: switching panels at every stop is
  the context switch this removes.
- **The rebase buttons stay in view**, pinned above the list, when the stack is longer than the
  view.
- **A stage button in the banner** (owner, 2026-12-12). Today the banner drops Continue as soon
  as a file is saved and shows only Abort, without saying why, and the user amends in the
  terminal. Instead the banner offers to stage what changed since the stop, and Continue amends
  it in; nothing about the rebase needs the terminal.
- **A submodule is staged only when the user changed it**: its checked-out commit moved since
  the stop by the user's hand, not because the rebase left it behind.

The fuller form, editing the commit's diff directly so the staging area stops mattering, is
[commit-diff.md](commit-diff.md).

Needs from core: the changes since the stop, and staging by path, served.

## A conflict stop works like an edit stop

Owner, 2026-12-12: rebasing is a stack operation, so a conflict is one more stop where the
commit is updated, not a separate mode.

- The stack waits at the conflicted commit until it is updated, as at an edit stop: resolve the
  files, and Continue takes them in. No separate "conflict resolved, ready to continue" state.
- **One place for the rebase buttons:** the *Local stack* banner. The Change view does not repeat
  Abort / Skip / Continue.
- **The Change view follows the rebase** to the commit it stopped at, after every Continue: the
  one being replayed or in conflict, never the one shown before.
- **The Gerrit views stay in front.** Complete Merge in the merge editor does not switch the side
  bar to Source Control. Ideally nothing switches at all; where VS Code switches by itself, the
  extension switches back, and only when ger opened the merge editor (owner, 2026-12-12).
- **Skip goes into the banner's "…" menu**, not beside Abort at the same weight: it throws the
  commit away, and today it can even hold the keyboard focus (owner, 2026-12-12).
- **Diff tabs that no longer apply can close by themselves**, as an option that is off by
  default: the stale diffs and merge editors ger opened, at a Continue and when the rebase ends,
  never a tab with unsaved edits (owner, 2026-12-12). Today they stay open, marked stale.

### What a conflict stop costs when it works like an edit stop

- **Conflict markers can be amended in.** A saved, half-resolved file counts as changed. Continue
  refuses while a file still holds markers (as `git diff --check` finds them) and names it.
- **"Changed since the stop" means something else here.** The conflicted files differ from the
  stop by definition; they are taken in when resolved, plus what the user changed besides.
- **No per-file "this one is done".** With several conflicted files, the view shows per file
  whether markers are left, in place of the merge editor's Complete Merge.

Recording a conflict in the commit and resolving it later, as Jujutsu does, so a rebase never
stops: an open question in [stack/recorded-conflicts.md](../stack/recorded-conflicts.md).

## The commit message at an edit stop (131)

The Change view rewords a commit of the local stack with no rebase (`POST /stack/reword`,
`core/rewrite/reword.py`), but refuses while a rebase is underway. At an edit stop the message
should be editable too, amended together with the code when the rebase continues.

A configurable line-length limit (subject and body may differ), shown as a ruler and a warning
on lines that are too long. Possibly a formatter that rewraps the body to it, keeping the
subject, footers such as `Change-Id:` and code blocks intact.

Needs from core: a reword at an edit stop (the message amended with the code on Continue).
