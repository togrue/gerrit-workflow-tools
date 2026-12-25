# The change number is the name shown

| | |
|--|--|
| **Status** | Not started |
| **Today** | [spec/change-and-commit-identifiers.md](../../spec/change-and-commit-identifiers.md) |

One `ger log` screen names commits by Change-Id prefix (`I5ee847`), by SHA (`chain blocked by
1c491a7`) and by change number (`ger checkout change:633`), and the inbox writes `c666`. Nothing
on the screen links them.

Decided 2026-12-25: a change that is on Gerrit is shown by its **change number**, as in Gerrit's
own UI; a commit that is only local by its short SHA. Every form stays accepted as input.

To settle when it is built: one spelling of the number (`633`, `c633` or `change:633`) that can
be pasted back into any command as shown.
