# The views run ger in the background, never in the terminal

| | |
|--|--|
| **Status** | Not started. Edit Commit Here, Check Out to Work On, Continue / Abort / Skip, Rebase onto Upstream, Push to Gerrit and Run ger setup type a `ger` line into the integrated *ger* terminal (`runInTerminal` in `vscode/src/launch.ts`, called from `vscode/src/review.ts`, `vscode/src/rebase.ts`, `vscode/src/extension.ts`) |
| **Today** | [flows.md § Extension command parity](../../flows.md#extension-command-parity), [vscode/README.md](../../../vscode/README.md) |
| **Depends on** | [architecture/target.md § 4](../architecture/target.md#4-a-shell-prompts-core-never-does) |

From the walk of 2026-12-12. Typing commands into the integrated terminal is not reliable: on
Windows it ran into several problems. It also pulls the eye to the bottom panel after every click, and the user then
amends there by hand because the view offers nothing else.

- **No view action types into a terminal.** Each one is a request to `ger serve`
  (decided 2026-12-25): no child process as a stopgap, which would be a second way into core to
  remove later. Only installing `ger` itself, where there is no service yet, starts a process.
- **The output goes to the `ger` output channel**, as the server's own log does today. The view
  shows the outcome and the `next:` step in its own words (principle 8); the channel is for
  whoever wants the detail.
- **Questions are asked by the view**, never by a prompt on stdin: the push is the
  [push page](push-from-views.md); anything else that needs an answer gets one view prompt,
  and core is called with the answers (target architecture § 4).
- **Progress and refusal are visible where the click was:** a spinner on the row or banner,
  and core's refusal in its own words (principle 6).

Order of the moves, each one task: the rebase steps (Continue / Abort / Skip) and Edit Commit
Here first, as they happen several times per rework; then check out and the upstream rebase;
the push with [push-from-views.md](push-from-views.md); `ger setup` and installing `ger`
last. The agent launch (`vscode/src/agent.ts`) keeps its own terminal: the agent is a program
the user watches.

Needs from core: edit, check out and the rebase steps served, each answering with the outcome
and the next step.
