# Target architecture: principles

| | |
|--|--|
| **Status** | Not started as a whole; each principle can be applied one operation at a time |
| **Today** | [architecture.md](../../architecture.md), [spec/commands/serve.md](../../spec/commands/serve.md) |

The number of clients may grow, so the contract between engine and shell is worth keeping
clean.

## 1. Operations live in core

Every user-visible operation is one core function from a request dataclass to a result
dataclass. A command is *parse → call → render text*; an endpoint is *parse → call →
serialise*. Neither builds an answer out of several core modules, as `server/views.py` and
`cli/commands/show.py` still do today (`ger log` and `GET /stack` already share
`load_stack_overview`).

## 2. One contract, generated

- `--json` and HTTP serialise the same result types.
- The TypeScript types of `vscode/` are generated from the Python dataclasses instead of being
  mirrored by hand (`vscode/src/api.ts`). The output is checked in, and CI fails when it differs
  (decided 2026-12-25).
- The contract is not presentation, so the JSON builders leave `render/`:
  `render/show_json.py`, `render/review_json.py`, and the JSON half of
  `render/agent_runbook.py`. After that, `render/` only formats text for a terminal.
- The service then imports neither `render/` nor `cli/common.py`. Today it needs `render/` for
  those builders, for the Markdown of `ger show --ai` (`render/show_markdown.py`) and for the
  text of suggested fixes (`render/suggested_fixes.py`), and `cli/common.py` for `failure_exit`
  and `ExitCode`.

## 3. Verdicts in core, words and icons in the shells

What a state *is* (how a commit relates to Gerrit, how urgent a chain is) is served as an enum.
A shell only maps it to text or an icon.

## 4. A shell prompts; core never does

An operation that needs answers from a person has three steps:

1. Core serves the state: the plan, whether it is ready and why not, and the values on offer
   (reviewer suggestions, history, validation).
2. The shell runs its own prompt loop. The rules it shows come from core and are not repeated
   in the shell.
3. The shell sends one command with the final choices. Core prepares again from them and
   executes, so no plan has to survive between two requests. The command names the head it
   previewed, and core refuses when the stack moved since.

`ger push` is the first operation to take this shape.
[ADR-0008](../../adr/0008-push-confirm-loop-stays-in-the-command.md) stands; the data behind its
prompts and the readiness verdict move into core.

## 5. Capability parity

Every capability is reachable from the command line and from the service.

- Parity is about what can be done, not about command names: reorder, squash and drop are
  `ger rebase` on the command line and a drag in the editor.
- A capability offered by only one shell is a written exception with a reason, agreed by the
  maintainer, in a guardrail of `tests/test_architecture.py`.
- Known gaps today: push is not served (the extension runs `ger push` in a terminal); undo and
  the reorder conflict preview (`GET /stack/moves`) have no command. Vote and publish are
  served (`GET`/`POST /vote`), but the extension does not use them yet.
  [flows.md](../../flows.md) lists the gaps per step.
