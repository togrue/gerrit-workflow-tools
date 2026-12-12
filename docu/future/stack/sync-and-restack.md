# `ger sync`, restack, adopt a newer patchset

| | |
|--|--|
| **Status** | Partial, see each section |
| **Today** | [spec/commands/rebase.md](../../spec/commands/rebase.md), [spec/commands/checkout.md](../../spec/commands/checkout.md), the upstream preview in [spec/commands/log.md](../../spec/commands/log.md) |
| **Depends on** | [rewrite-engine.md](rewrite-engine.md) |

## `ger sync`

Fetch upstream, drop commits already merged (matched by Change-Id, not by patch), rebase the
rest, with the conflict preview *before* starting. Built on *simulate* with a new base.

Exists: the upstream conflict preview (`core/rewrite/upstream_moved.py`, shown in `ger log`,
`GET /stack` and the *Local stack* view); `ger rebase --drop-merged-equivalent`, which drops by merged-with-the-same-code,
not by Change-Id; the extension's *Rebase onto the Upstream*. `sync` is today an alias of
`checkout` (`cli/main.py`). Missing: the fetch and the engine.

## Restack after amend

Amending a mid-stack commit outside `ger edit` leaves its descendants on the old version.
Detect it by Change-Id and replay them. Built on plan + simulate. Not started (`restack` is an
alias of `rebase`).

## Adopt a newer remote patchset from the stack view

Gerrit's "Rebase" button or a co-author uploads PS n+1; the stack view offers to take it into
the local stack. Built on the Gerrit overlay + plan.

Exists: the diverged state per row (`core/stack/change_status.py`, drawn by `vscode/src/stackRows.ts`), and
`ger checkout` taking a newer patchset into the local version (`core/checkout/`).
Missing: the action in the stack view.
