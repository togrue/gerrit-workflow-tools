# Local stack view: what users expect

| | |
|--|--|
| **Status** | Partial. Done and removed from here: drag insertion line, selection follows the commit by Change-Id, few inline icons, conflicts in the merge editor with Continue/Abort/Skip, diverged marker per row |
| **Today** | [vscode/README.md](../../../vscode/README.md) |

What people bring from stack tools (Graphite, Sapling's ISL, GitButler, jj UIs) and from VS
Code itself, against what the stack view does today. Most rows are extension-only and small;
they can go before the engine (phase 0 in [stack/README.md](../stack/README.md#phases)).

| Expectation | Today | Change |
|-------------|-------|--------|
| **Undo is always there**, not only in a toast that disappears | "Undo" button on the notification after a rewrite | A permanent *Undo last stack change* in the view title and `Ctrl+Z` while the view has focus, backed by the [operation log](../stack/undo-and-oplog.md) |
| **No confirmation for what can be undone** | Drop asks in a modal dialog, and so does Skip during a rebase | Drop and Skip at once, offer undo. Keep modals for what cannot be taken back (push, vote, abandon on Gerrit) |
| **The row moves at once** (optimistic update), and snaps back on refusal | The view waits under a progress indicator until the server answers | Reorder the rows locally, spinner on the moved row, revert and show the reason on refusal |
| **Several moves, one rewrite** | Every drag rewrites the stack | Plan the order, then execute it ([stack/plan-then-execute.md](../stack/plan-then-execute.md)) |
| **Keyboard first**: move like moving lines | Up/Down/Home/End and Enter work | `Alt+Up` / `Alt+Down` to move, `Delete` to drop, `F2` to reword |
| **Several commits at once** | Multi-select moves a run of commits and copies their ids; squash and drop are hidden for several rows | Squash or drop a run of commits as one rewrite |
| **Actions say where they happen** | Some titles name the place (*Edit Commit Here*, *Check Out to Work On*, *Leave Review Checkout*) | Every action that changes files names the place: *this checkout*, *review worktree* |
| **Empty states lead somewhere** | "No local commits" | Links to create a commit or pull a change from the inbox |
| **Never frozen**: other views stay live during a long operation | Progress shows in the view; every request but `GET /activity` and `GET /file` is serialised | Reads off the lock ([service-speed.md](../architecture/service-speed.md)) |
