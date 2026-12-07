# An agent fixes private notes

| | |
|--|--|
| **Status** | Not started. Writing notes works; the runbook skips local chains (`not chain.local` in `core/attention/agent_runbook.py`) |
| **Today** | [flows.md § Local review flow](../../flows.md), [spec/commands/comment.md](../../spec/commands/comment.md) |

The local review flow as intended: an agent walks the stack and writes notes, a human adds
notes, then an agent fixes them. For that the runbook hands local chains (notes and local
drafts) to the agent like Gerrit chains.
