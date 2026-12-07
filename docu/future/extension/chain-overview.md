# A whole chain in one editor tab

| | |
|--|--|
| **Status** | Not started. The Change view shows one change at a time (`vscode/src/changeView.ts`) |
| **Today** | [vscode/README.md](../../../vscode/README.md) (*Change*) |
| **Depends on** | [change-view-room.md](change-view-room.md) |

Issues 44 and 64 together. A chain overview in the editor area: one collapsible section per
change that needs attention, its hunks with their comment chains and CI findings at their
lines. Per hunk two actions: *Edit Commit Here* and *Fix into this commit* (the latter behind
the fold check, see [rework-loop.md](rework-loop.md)). Editing happens in the working file,
never inside a rendered old hunk.

For a reviewer it is the combined diff of the chain with all its comments; for an author
fixing from the top it is the place that shows the whole chain.

Needs from core: a chain-wide diff and comment listing.
