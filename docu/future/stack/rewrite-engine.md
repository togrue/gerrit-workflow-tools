# One stack-rewrite engine

| | |
|--|--|
| **Status** | Partial: only reword builds the new chain in the object store and applies it with `update-ref` (`core/rewrite/reword.py`); the rewrite modules already share one package, `core/rewrite/` |
| **Today** | [stack/README.md § Where we are](README.md#where-we-are), [spec/commands/rebase.md](../../spec/commands/rebase.md), [spec/commands/edit.md](../../spec/commands/edit.md) |

## The engine

Every history edit becomes **plan → simulate → apply → record**:

1. **Plan**: a *stack plan* is the `StackStep` list `core/rewrite/reorder.py` already has (today `pick`,
   `fixup`, `fixup-take-message`, `drop`), extended with `edit` (stop here), `reword` (new
   message), `split`, and a new **base** (for rebasing onto upstream). One type for every
   operation.
2. **Simulate**: the batched `merge-tree` + tree replay from `core/rewrite/preview.py`, generalised.
   It builds the whole new chain in the object store (`commit-tree` per pick), worktree untouched.
   Result: either the new head and an old → new commit map, or the first conflict. Today only
   `reword.rewrite_messages` builds a real new chain, and it returns no map;
   `preview.py` and `upstream_moved._replay` only find the first conflict.
3. **Apply**:
   - *Clean simulation, clean worktree:* `update-ref` the branch to the simulated head and
     `read-tree -m -u` the worktree. No rebase runs, so nothing can half-fail, and **what was
     previewed is exactly what lands**.
   - *Conflict, or a step that stops (`edit`):* fall back to `git rebase -i` with the todo from
     the same plan, so the user resolves in the usual place.
4. **Record**: every apply appends to the operation log
   ([undo-and-oplog.md](undo-and-oplog.md)).

`reorder.py`, `preview.py` and `reword.py` already sit together in `core/rewrite/`, but each
builds and applies its own rewrite. The engine puts them, the edit sequence editor
(`cli/rebase/sequence_editor.py`) and the rebase todo generation (`cli/rebase/enricher.py`)
behind one owner in `core/rewrite/`, which the module catalog and `tests/test_architecture.py`
then pin. It needs an ADR: "rewrites are
computed in the object store; `git rebase` is the fallback for stops and conflicts".

**Done when** the existing reorder, preview and e2e tests pass unchanged and a clean reorder
starts no rebase. Lands as a refactor with no new features.

**Performance** (owner, 2026-12-25, with the go-ahead for this engine): any slowdown the user waits
for has to be justified. Time reorder, reword and the upstream rebase before and after, on a long
stack and in a large repository, and state the numbers in the pull request.

## One repo state verdict

One verdict in core: clean, dirty, rebase stopped (on which commit, which files), review
checkout active. Every mutation endpoint and command refuses or offers continue/abort from it.

Today the rebase part has one owner (`core/rewrite/rebase_state.py`: `RebaseProgress`,
`RebaseStop`, `RebaseAction`; `rebase_refusal` in `core/rewrite/rebase_next_step.py`) and the
history-rewrite refusals are shared (`history_rewrite_refusal` in `core/rewrite/refusal.py`).
Still, `reorder.py`, `reword.py`, `cli/commands/checkout.py`, `cli/commands/edit.py` and
`cli/commands/rebase.py` ask `rebase_refusal` or `rebase_in_progress` themselves, and there is
no single clean/dirty/review-checkout verdict. The extension's Continue/Abort/Skip UI is done.
