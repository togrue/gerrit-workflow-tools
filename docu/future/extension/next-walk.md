# One Next walk

| | |
|--|--|
| **Status** | Not started. Today: *Next / Previous Unresolved Comment* (`Alt+F9`) walks the unresolved chains of the change shown, across its files; `ger review --next` / `--prev` and `ger edit` walk changes on the command line |
| **Today** | [vscode/README.md](../../../vscode/README.md) (*Change* → Comments), [spec/commands/review.md](../../spec/commands/review.md), [spec/commands/edit.md](../../spec/commands/edit.md) |

Principle 2: **one key for the next thing that needs me.** One walk through the open change's
unresolved comment chains, its CI findings and its unreviewed files, then on to the next member
of the chain (reviewing) or the next commit that needs edit attention (reworking).

Needs from core: the walk order served, as the attention walk is for `ger edit`, so the
extension does not decide the order itself.
