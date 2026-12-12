# Guided `ger reply`

| | |
|--|--|
| **Status** | Not started. A bare `ger reply` exits 2 today |
| **Today** | [spec/commands/reply.md](../../spec/commands/reply.md), [spec/commands/edit.md](../../spec/commands/edit.md) |

## Walk the open chains

`ger reply` with no `CHAIN` on a TTY walks the open chains of HEAD's change, the commit an edit
stop leaves you on. For each one it prints the chain and asks `[d]one  [r]eply  [s]kip  [q]uit`.
*Reply* opens your editor (git's editor lookup) with the chain quoted as `#` lines, which are
dropped from the message as in `git commit`. A chain that already has your draft shows it and
offers `[k]eep` in place of *skip*. Without a TTY and without `CHAIN`, it exits `2`.

## `ger edit` lists open chains at each stop

At every attention-walk stop, `ger edit` lists the open comment chains of the commit, with
`--json` for agents, so the agent loop does not need a separate `ger show --json`.
