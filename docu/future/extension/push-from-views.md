# Push from the views

| | |
|--|--|
| **Status** | Not started. *Push to Gerrit…* runs `ger push` in the *ger* terminal, where it can ask (`push` in `vscode/src/rebase.ts`); the push is not served |
| **Today** | [spec/commands/push.md](../../spec/commands/push.md), [vscode/README.md](../../../vscode/README.md) (*Local stack*, Push) |
| **Depends on** | [architecture/target.md § 4](../architecture/target.md#4-a-shell-prompts-core-never-does) |

The author loop still ends in a terminal prompt. In the views instead: the **preview** (what
each commit becomes, which votes a code change drops, the drafts that go along) and **one
confirmation**. The preview data and the readiness verdict already live in core (`core/push/`).

Needs from core: the push plan served, and a push request that names the head it previewed, so
core refuses when the stack moved since. [ADR-0008](../../adr/0008-push-confirm-loop-stays-in-the-command.md)
stands: the command keeps its own confirm loop. Until Gerrit has answered, the view reads
"sending", never "pushed".
