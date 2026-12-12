# Edit the commit as its diff

| | |
|--|--|
| **Status** | Not started. Today a stop shows the working file, and the commit's diff only in a separate tab that goes *stale* once the file changes (`vscode/src/staleDiffs.ts`) |
| **Today** | [vscode/README.md](../../../vscode/README.md) (*Change* → Files) |
| **Depends on** | [rebase-stage-continue.md](rebase-stage-continue.md), [change-view-room.md](change-view-room.md) |

From the walk of 2026-12-12. At an edit stop the user does not think in index and work tree:
they change the commit. The view should let them edit the commit's diff directly, so the
staging area stops being a concern.

## The diff you edit

- At a stop, the file opens as the commit's diff against its parent, with the right side
  editable.
- **Two tones:** what the commit already changes is shown muted; what was edited since the stop
  is shown saturated. The user sees at once what the amend adds.
- Continue takes what changed since the stop ([rebase-stage-continue.md](rebase-stage-continue.md)),
  so there is no separate stage step in the common case.

## The combined diff of the change

- One editor tab with **all files of the change and their comments**, the diff of each file in
  turn (VS Code's multi-file diff).
- From a file in it to that file's own diff and back, with one click or key.
- The **commit message** is editable at the top of it, amended with the code
  ([the message at an edit stop](rebase-stage-continue.md#the-commit-message-at-an-edit-stop-131)).
- Opened from a change's comment count ([comments.md § Counts](comments.md#counts-instead-of-a-list)),
  focused on the comments.

The [chain overview](chain-overview.md) is the same tab for a whole chain.

Needs from core: the change's files, its diff and its comments in one request, and the paths
changed since the stop (`stop_changes` in `core/rewrite/rebase_state.py`) served.
