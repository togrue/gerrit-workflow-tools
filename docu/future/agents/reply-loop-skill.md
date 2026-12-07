# An agent skill for the reply loop

| | |
|--|--|
| **Status** | Not started |
| **Today** | [spec/commands/reply.md](../../spec/commands/reply.md) |
| **Depends on** | [review/guided-reply.md](../review/guided-reply.md) |

A packaged agent skill that drives the edit → reply → (human) push loop: walk the edit-attention
stops, fix the code, answer each open chain with a draft, and leave publishing to the human's
`ger push`.
