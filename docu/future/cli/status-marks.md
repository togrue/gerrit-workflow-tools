# One table of status marks

| | |
|--|--|
| **Status** | Not started. `ger log` has its tokens in `render/status_fmt.py`, `ger inbox` its own in `render/inbox_text.py`, the extension its own in `vscode/src/stackRows.ts` and `vscode/src/chainRows.ts` |
| **Today** | [Reading-ger-log.md](../../Reading-ger-log.md), [spec/commands/log.md](../../spec/commands/log.md), [spec/commands/inbox.md](../../spec/commands/inbox.md) |
| **Depends on** | [architecture/target.md § 3](../architecture/target.md#3-verdicts-in-core-words-and-icons-in-the-shells) |

The same state is drawn three ways, and the letters of `ger log` are explained only in `--help`.
Decided 2026-12-25:

- Core serves the verdict as an enum. One table gives each verdict its mark and colour, and
  `ger log`, `ger inbox` and the extension all read it.
- **In the terminal a mark stays a single letter.** The owner chose the letters to save space in
  the line; the shared table must not widen a row.
- A one-line legend stands under the output.
- `chain blocked by …` is kept for what the user can act on. Waiting for a review is the normal
  state and is not reported as a block.
