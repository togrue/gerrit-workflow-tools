# One stack-rewrite engine

| | |
|--|--|
| **Status** | Partial: reorder, fold and drop (`core/rewrite/reorder.py`) and reword (`core/rewrite/reword.py`) build the new chain in the object store and move the branch to it ([ADR-0016](../../adr/0016-rewrites-are-computed-in-the-object-store.md)). The rebase onto the upstream, `edit`, and one plan type for all of them are left |
| **Today** | [stack/README.md § Where we are](README.md#where-we-are), [spec/commands/rebase.md](../../spec/commands/rebase.md), [spec/commands/edit.md](../../spec/commands/edit.md) |

## The engine

Every history edit becomes **plan → simulate → apply → record**:

1. **Plan**: a *stack plan* is the `StackStep` list `core/rewrite/reorder.py` already has (today `pick`,
   `fixup`, `fixup-take-message`, `drop`), extended with `edit` (stop here), `reword` (new
   message), `split`, and a new **base** (for rebasing onto upstream). One type for every
   operation.
2. **Simulate**: `core/rewrite/_new_chain.py` builds the whole new chain in the object store,
   worktree untouched, or names the first conflict. Left: an old → new commit map in its answer,
   a new base with the commits that are upstream already left out (`upstream_moved._replay` only
   finds the first conflict), and new messages (`reword.rewrite_messages` is its own builder).
3. **Apply**: a clean simulation is put on the branch with `git reset --keep`. A conflict of the
   upstream rebase, or a step that stops (`edit`), falls back to `git rebase -i` with the todo from
   the same plan, so the user resolves in the usual place. Left: carrying uncommitted changes
   along without a rebase; a reorder that ends in the same tree need not touch them at all.
4. **Record**: every apply appends to the operation log
   ([undo-and-oplog.md](undo-and-oplog.md)).

The engine puts `reorder.py`, `preview.py`, `reword.py`, the edit sequence editor
(`cli/rebase/sequence_editor.py`) and the rebase todo generation (`cli/rebase/enricher.py`)
behind one owner in `core/rewrite/`, which the module catalog and `tests/test_architecture.py`
then pin.

**Done when** a clean `ger rebase` onto the upstream starts no rebase either, and one builder makes
every new chain. Lands as a refactor with no new features.

**Performance** (owner, 2026-12-25, with the go-ahead for this engine): any slowdown the user waits
for has to be justified. Time reword and the upstream rebase before and after, on a long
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
