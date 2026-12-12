# Vote and publish from the views

| | |
|--|--|
| **Status** | Partial: served by `GET /vote` (what it would send, the votes on offer) and `POST /vote` (sends the votes and publishes your drafts), `server/_vote.py` over core's `plan_vote` / `send_vote`; the extension does not call them, so a review ends with `ger review --vote` in a terminal |
| **Today** | [spec/commands/review.md](../../spec/commands/review.md), [spec/commands/serve.md](../../spec/commands/serve.md) |

A review ends where it happened: the vote, and the drafts published with it, from the Change
view or *Review chains*, for one change or the whole chain (`--chain`). One confirmation, since
it leaves the machine; the view says what will be sent (`GET /vote`) before the button is
pressed, and reads "sending" until Gerrit has answered. `GER_NO_PUBLISH` blocks it as it blocks
the command.

Decided 2026-12-15 ([review-loop.md](review-loop.md)): while reviewing, the Change view header
offers the votes you may give (−1, +1, and +2 where allowed) beside the draft count. The
confirmation lists the drafts that go out with the vote, as `ger review --vote` does today. On
someone else's change, every hint says drafts are published with your vote, never with a push.

## Submit the chain (owner, 2026-12-12)

When every change of a chain is submittable, *Review chains* and the Change view offer *Submit
chain* in place of *Open in Gerrit*. One confirmation, since it leaves the machine; it reads
"submitting" until Gerrit has answered.

Needs from core: a submit, with its command (no `ger submit` exists yet), served; the
submittable state is already read (`MemberProgress` in `core/review/chain_progress.py`).
