# Stack: rewriting the local stack

Where the **local stack** handling should go next. First written 2026-11-11 as the commit-chain
roadmap; split into topics 2026-11-30.

| Topic | Status | What |
|-------|--------|------|
| [rewrite-engine.md](rewrite-engine.md) | Partial | One engine for every history edit: plan → simulate → apply → record; one *repo state* verdict |
| [undo-and-oplog.md](undo-and-oplog.md) | Partial | The extension's undo from the operation log |
| [plan-then-execute.md](plan-then-execute.md) | Not started | Plan moves, squashes and drops, see the conflicts, execute once; `ger move`, `ger squash`, `ger drop` |
| [sync-and-restack.md](sync-and-restack.md) | Partial | `ger sync`, restack after amend, adopt a newer remote patchset |
| [absorb-split-insert.md](absorb-split-insert.md) | Not started | Absorb working-tree hunks, split a commit, insert a commit at a position |
| [recorded-conflicts.md](recorded-conflicts.md) | Open question | A conflict recorded in the commit and resolved later, as Jujutsu does, instead of a stop |

What the extension's *Local stack* view should do with these is in
[extension/stack-view.md](../extension/stack-view.md).

Deliberately left out until someone asks: multiple stacks per branch (a stack *graph*), and
cross-repository topics.

## Where we are

| Operation | Path today |
|-----------|-----------|
| reorder, squash, drop (extension, `POST /stack/rewrite`) | `core/rewrite/reorder.py`: the new chain built in the object store (`core/rewrite/_new_chain.py`), then `git reset --keep`; `git rebase -i` with a generated todo where that cannot be done ([ADR-0016](../../adr/0016-rewrites-are-computed-in-the-object-store.md)) |
| edit, drop (`ger edit`) | `cli/commands/edit.py`: `git rebase -i` with `cli/rebase/sequence_editor.py` patching one line |
| reword (`ger reword`, `ger edit --reword`, the Change view, `POST /stack/reword`) | `core/rewrite/reword.py`: `commit-tree` per commit plus `update-ref`, no rebase |
| rebase onto upstream | `cli/commands/rebase.py`: `git rebase -i` with `cli/rebase/enricher.py` |
| fix | `ger fix`: `git commit --fixup` after a fold check (`fixup_fold_conflict` in `core/rewrite/preview.py`), folded by a later autosquash or at once |
| take a newer patchset | `core/checkout/` (`ger checkout` update/merge) |
| undo | `ger undo` from the operation log (`core/rewrite/undo.py`); the extension's `POST /stack/undo` only for the rewrite just made |

Several routes for "replace the stack with a rewritten one". They live in one package,
`core/rewrite/`, and their refusals are shared (`core/rewrite/refusal.py`,
`rebase_refusal` in `core/rewrite/rebase_next_step.py`), but each route still builds and applies
its own rewrite. Reorder and reword land what they built; `ger edit` and `ger rebase` start a
rebase, and what they preview is not the thing that runs.

## Phases

0. **Stack view quick wins** that need no new service endpoints
   ([extension/stack-view.md](../extension/stack-view.md)): permanent undo, drop without a
   modal, keyboard moves, empty-state links.
1. **Engine, no new features** ([rewrite-engine.md](rewrite-engine.md)).
2. **Operation log and `ger undo`** ([undo-and-oplog.md](undo-and-oplog.md)).
3. **`ger sync`, then restack after amend** ([sync-and-restack.md](sync-and-restack.md)).
4. **One *repo state* verdict** in core ([rewrite-engine.md](rewrite-engine.md#one-repo-state-verdict)).
5. **Absorb, then split and insert** ([absorb-split-insert.md](absorb-split-insert.md)).
6. **Service speed** ([architecture/service-speed.md](../architecture/service-speed.md)),
   independent of 2–5.

Each phase lands as its own refactor commit plus feature commit, per [AGENTS.md](../../../AGENTS.md).
