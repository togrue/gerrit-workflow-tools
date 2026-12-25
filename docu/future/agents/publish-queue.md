# An agent's publish waits for the human

| | |
|--|--|
| **Status** | Not started. `GER_NO_PUBLISH=1` makes publishing fail (`publish_blocked` in `core/gerrit/comments.py`); whoever starts the agent has to set it, and the agent can unset it |
| **Today** | [flows.md § Review flow](../../flows.md), [spec/commands/reply.md](../../spec/commands/reply.md) |
| **Depends on** | [cli/publish-command.md](../cli/publish-command.md) |

Decided 2026-12-25: publishing needs a human's confirmation, given through `ger serve` or the
extension. What an agent asks to publish is queued as "for you to send": the drafts, the vote and
the message, shown to the human, who sends or discards it. This is principle 9 of
[extension/README.md](../extension/README.md#principles), enforced instead of advised.

Open:

- How core tells an agent's request from a human's without trusting the agent to say so.
- What a human without the extension or a running service confirms with.
- What it guards against. An agent that can read the Gerrit token can call Gerrit without ger;
  only an account without publish rights stops that.
