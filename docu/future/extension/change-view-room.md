# Room for the Change view

| | |
|--|--|
| **Status** | Not started. The Change view is a side bar webview (`vscode/src/changeView.ts`); its From / To pickers with a remembered default mode are done (66), and so is the noisy "ahead of Gerrit / only rebased" note (135) |
| **Today** | [vscode/README.md](../../../vscode/README.md) (*Change*) |

Issue 64. The three views share the side bar about equally: *Local stack* and *Review chains*
leave much of their height empty, while the Change view fits only the message, the pickers and
the first file before it scrolls, with the comments below the fold.

- A compact Change view in the side bar, and **Open in Editor**: the full change as an editor
  tab, like a pull request page.
- *Review chains* and *Local stack* take the height of their content; the Change view gets the
  rest.
- While a change is reviewed or reworked, the Change view takes the side bar and the two lists
  fold to their headline (a proposal from the walk of 2026-11-25, not decided).

## Review chains in the editor area (owner, 2026-12-12)

While a chain is reworked, *Review chains* in the side bar is of no use: it takes a third of the
height and shows other people's work. It moves to the editor area, as a page opened from an
icon in the side bar and from a command (`Ctrl+Shift+P`). The side bar then shows what the
rework needs: *Local stack* and the Change view.

The [chain overview](chain-overview.md) is the same move for a whole chain.
