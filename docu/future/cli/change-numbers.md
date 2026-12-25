# The change number in the remaining outputs

| | |
|--|--|
| **Status** | Started: `ger log` and the inbox name a change by its number |
| **Today** | [How ger prints a change](../../spec/change-and-commit-identifiers.md#111-how-ger-prints-a-change-c120045) |

Decided 2026-12-25: a change that is on Gerrit is shown by its **change number**, a commit that is
only local by its short SHA (`commit_name` in `render/status_fmt.py`).

Left: the rows of `ger push`'s preview, the lines of `ger edit`, `ger fix` and `ger rebase`, and the
commit named by `ger ci`'s hint. They print the SHA and do not all have the change at hand;
asking Gerrit only to name a commit is not worth a wait.
