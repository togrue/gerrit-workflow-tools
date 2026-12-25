# Rewrites are computed in the object store; `git rebase` is the fallback

Reordering, folding or dropping commits of the **local stack** used to run twice: `git merge-tree`
previewed it, then `git rebase -i` did it. The preview and the rebase could disagree, and the
rebase moved the work tree through every step on its way, so each file it touched was written
again even when it ended up as it was.

## Decision

The rewrite is built once, as commits in the object store, before anything moves
(`core/rewrite/_new_chain.py`): each pick by the merge the rebase runs, then `git commit-tree` for
each commit that is new. When every pick applies, the branch, the index and the files that differ
go to the result in one step (`git reset --keep`, which refuses rather than overwrite a file of
yours). When one conflicts, the rewrite is refused and nothing has moved. What was simulated is
what lands.

`git rebase -i` still does it where the object store cannot, or where its result would differ:

- uncommitted changes have to be carried along (`--autostash`);
- a pick becomes empty: the rebase stops there;
- the rebase would do more here: a hook it runs (`pre-rebase`, `post-rewrite`, `post-checkout`,
  `prepare-commit-msg`, `post-commit`), signing (`commit.gpgSign`), moving other branches along
  (`rebase.updateRefs`), copying notes (`notes.rewriteRef`), `commit.cleanup`;
- a message or author that is not UTF-8, or an `amend!` commit whose message is taken over;
- git is older than 2.49, whose `merge-tree --stdin` cannot chain picks in one process.

## Considered options

**`update-ref` plus `read-tree -m -u`.** The same result as `git reset --keep` in two steps, with a
state between them to recover from.

**Run the hooks ourselves.** Rejected: which hook runs when, with which arguments, is git's to
decide and changes between versions. A repository that has one gets the rebase it had before.

**Chain the picks one process at a time on an older git.** Left out: a second way to build the
chain, slower, for versions that work as they did.

## Consequences

- `tests/test_new_chain.py` holds the two ways to the same commits: tree, author, committer,
  message. A new kind of step is added to both.
- The reflog shows one entry for a rewrite, `ger rewrite: …`, instead of the rebase's.
- A file that is the same before and after keeps its modification time: no needless rebuild.
- The pre-commit hook and the `commit-msg` hook do not run, as they did not in the rebase.
