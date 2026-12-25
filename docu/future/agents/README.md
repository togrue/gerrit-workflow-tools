# Agents in the review and rework loops

Today: `ger serve`'s `/agent/runbook` ([spec/commands/serve.md](../../spec/commands/serve.md))
and `GER_NO_PUBLISH=1`, which blocks `ger push --publish-comments`, `ger reply --publish`,
`ger review --vote` and the service's `POST /vote` (`publish_blocked` in `core/gerrit/comments.py`). The flows are in [flows.md](../../flows.md).

| Topic | Status | What |
|-------|--------|------|
| [vote-policy.md](vote-policy.md) | Not started | An agent gives at most Code-Review+1 and says what it would give |
| [publish-queue.md](publish-queue.md) | Not started | What an agent wants to publish waits for the human to send it |
| [fix-notes.md](fix-notes.md) | Not started | An agent fixes the private notes a human wrote |
| [reply-loop-skill.md](reply-loop-skill.md) | Not started | A packaged skill that drives edit → reply → (human) push |
