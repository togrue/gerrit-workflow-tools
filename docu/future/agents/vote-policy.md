# Agent vote policy

| | |
|--|--|
| **Status** | Not started; `GER_NO_PUBLISH=1` only blocks all publishing, the vote with it (`send_vote` in `core/review/target.py`) |
| **Today** | [flows.md § Review flow](../../flows.md), [spec/commands/review.md](../../spec/commands/review.md) |

When an agent reviews, it gives at most Code-Review+1 and says what it would really give. The
policy lives in core, so every shell an agent uses enforces it.
