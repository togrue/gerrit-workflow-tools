# The rework loop: edit the commit or fix from the top

| | |
|--|--|
| **Status** | Partial: the fold check exists, `ger fix` refuses a fixup that does not fold in cleanly and names `ger edit` (`fixup_fold_conflict` in `core/rewrite/preview.py`, `cli/commands/fix.py`); nothing in the views uses it |
| **Today** | [flows.md § Rework flow](../../flows.md#rework-flow-your-own-chain), [spec/commands/fix.md](../../spec/commands/fix.md), [spec/commands/edit.md](../../spec/commands/edit.md) |

Today, on `dev`: select a commit in *Local stack* → its comments in the Change view → click one
to open its file at the line → fix the code → *Reply* or *Reply Done* as a draft → *Edit Commit
Here* runs `ger edit` in the terminal, where you amend → *Continue* → *Push to Gerrit* runs
`ger push`, which publishes the replies. The terminal is needed to amend and to run tests.

## Which way: edit each commit (A) or fix from the top (B)

Both stay, and the tool says which one fits a given fix. B is right for small fixes in lines no
later commit touches; A for anything else. The line between them is one check core has: does
this change fold cleanly into its commit, and do the commits above it still replay.

## Absorb from the views

B today needs a commit named per fix. **Absorb**: edit at the top, one action; each hunk goes to
the commit that last touched its lines when the fold check passes, the rest are listed with the
reason. No target to name, no fixup rows. The core side is
[stack/absorb-split-insert.md](../stack/absorb-split-insert.md#absorb).

## *Fix on top* as a reply

A comment whose fix belongs in a new commit on top, instead of comments that float in a local
overlay: a draft "Fixed in {change}" on the original comment, a trailer on the new commit naming
the comment, and `ger push` fills in the new change and resolves the chain. At the top of the
chain the commit lists what it addresses. Gerrit holds the truth, and nothing local can drift
across machines, reorders or squashes.
