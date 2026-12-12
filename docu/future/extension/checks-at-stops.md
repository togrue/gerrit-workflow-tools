# Checks at a stop

| | |
|--|--|
| **Status** | Not started; tests are run by hand in a terminal |
| **Today** | [vscode/README.md](../../../vscode/README.md) (*Local stack*, during a rebase) |

## A test command at a stop

A `ger.testCommand` setting the views run at an edit stop, with its result on the row.

## Does a rewritten commit still compile?

CI does the final check, and it runs while the author keeps working; a local build holds the
checkout and stops the work. So the first answer is to let CI check early (a push as work in
progress, the result brought back to its line), and a local check only where it is short and
cheaper than the CI round it saves.

A per-repository check command, **recommended, never forced**, and only where a break is likely:
after a fix was folded into a commit below the top, after a resolved conflict, after an applied
suggested edit. Not before every Continue and not before every push. ger remembers the result by
tree, so the same content is not checked twice. The push preview names the commits whose content
was rewritten and never checked, as a note.
