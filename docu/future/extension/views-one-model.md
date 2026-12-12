# One selection model and one look for the three views

| | |
|--|--|
| **Status** | Partial: all three views are webviews on one row list with keyboard selection (`vscode/media/common.js`), Review chains since #148 (`vscode/src/chainRows.ts`, `vscode/media/chains.js`), with Local stack's badges and sync icons |
| **Today** | [vscode/README.md](../../../vscode/README.md) (*Review chains*, *Local stack*) |

Issues 97, 42 and 70. What is left:

## One selection across Review chains and Local stack (42)

A selection can exist in both lists at once, and then it is unclear which one the Change view
shows. Selecting in one clears the other; the Change view follows the one selection there is.
*Local stack* keeps multi-select. Open: what the Change view shows for several selected
commits (a placeholder, what they have in common, or a range view).

## Fewer, shorter details per row (70)

The first row of *Review chains* repeats the headline the status bar already shows
(`headline` in `chainRows.ts`). Fold it into the cleanup of the row details: fewer, shorter
details, no line that only repeats another. A row says *that* something needs work with an
icon or marker; the reasons stay in the hover and the Change view.

## The same colours in both lists (owner, 2026-12-12)

- *Local stack* rows carry the coloured status dot that *Review chains* rows have; today its
  dots are plain white, so one commit looks different in the two lists.
- A +1 and a +2 have different colours, in every view.

## Every label earns its place (owner, 2026-12-15)

Every label and text in a view has a purpose, and where it can, an action on it; text without
both is visual noise and goes. A change-id copies on click; a change number opens the change; a
chain header shows the chain's topic (or its top change's subject), not the number its first row
repeats. Your own vote is a marker in its own colour (+1 and +2 differ), not the words "you +1".

## A short headline in the Change view (owner, 2026-12-12)

The Change view's headline is a sentence today ("Local changes not pushed, awaiting review,
drafts to publish with the push"). It becomes a short state with icons, such as *Not pushed ·
1 draft*; the sentence moves into the tooltip.

## Startup cost (97, step 3)

Measure what the webviews cost at startup against the tree they replaced.
