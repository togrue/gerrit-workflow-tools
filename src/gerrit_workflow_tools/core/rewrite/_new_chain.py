"""The rewritten **local stack**, built in the object store: no worktree touched, no rebase started.

What ``git rebase -i`` would leave behind, commit for commit: every pick merged as the rebase
merges it (:mod:`~gerrit_workflow_tools.core.rewrite._replay_session`), then one ``git commit-tree``
per commit that is new. A commit that stays where it is keeps its id.

It answers only where it is sure to give what the rebase gives. Where the rebase would do more
(:func:`_rebase_does_more`) or stop on a commit that became empty, and with a git older than 2.49,
the caller runs the rebase itself
([ADR-0016](../../../../docu/adr/0016-rewrites-are-computed-in-the-object-store.md)).
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.git.run import git
from gerrit_workflow_tools.core.rewrite._replay_session import answers_line_by_line, replay_in_one
from gerrit_workflow_tools.core.rewrite.preview import PickConflict
from gerrit_workflow_tools.core.stack.local_stack import Commit, RewriteCommit, read_rewrite_rows


_REBASE_HOOKS = ("pre-rebase", "post-rewrite", "post-checkout", "prepare-commit-msg", "post-commit")
_AUTHOR = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE")


@dataclass
class _NewCommit:
    """One commit of the new chain: *first* with what was folded into it."""

    first: RewriteCommit
    tree: str
    message: str
    folded: bool = False


def _rebase_does_more(cwd: Path | str, settings: Settings) -> bool:
    """Whether a rebase here does something ``commit-tree`` does not: run a hook, sign, move other
    branches along (``rebase.updateRefs``), copy notes, or clean messages up."""
    if settings.flag("commit.gpgSign") or settings.flag("rebase.updateRefs"):
        return True
    if settings.get("notes.rewriteRef") or settings.get("commit.cleanup"):
        return True
    asked = git("rev-parse", "--git-path", "hooks", cwd=cwd, check=False)
    if asked.returncode != 0:
        return True
    hooks = Path(cwd) / asked.stdout.strip()
    return any((hooks / name).is_file() and os.access(hooks / name, os.X_OK) for name in _REBASE_HOOKS)


def _folded(kept: Sequence[tuple[RewriteCommit, str]], trees: Sequence[str]) -> list[_NewCommit]:
    """The commits *kept* makes, each fold taken into the commit below it. The author stays the lower one's."""
    made: list[_NewCommit] = []
    for (row, action), tree in zip(kept, trees, strict=True):
        if action == "pick":
            made.append(_NewCommit(row, tree, row.body))
            continue
        into = made[-1]
        into.tree, into.folded = tree, True
        if action == "fixup-take-message":
            into.message = row.body
    return made


def _write(cwd: Path | str, base: str, made: Sequence[_NewCommit]) -> str | None:
    """The commits written on *base*; the new tip, or ``None`` when git refuses one (no committer identity)."""
    tip = base
    for commit in made:
        row = commit.first
        if not commit.folded and row.parents[0] == tip:
            tip = row.sha  # where it already is
            continue
        author = {key: row.ident_env[key] for key in _AUTHOR}
        done = git(
            "commit-tree", commit.tree, "-p", tip, "-F", "-", cwd=cwd, env=author, input=commit.message, check=False
        )
        if done.returncode != 0:
            return None
        tip = done.stdout.strip()
    return tip


def build_new_chain(
    cwd: Path | str, base: str, stack: Sequence[Commit], steps: Sequence[tuple[Commit, str]], *, settings: Settings
) -> str | PickConflict | None:
    """The tip of *stack* (sitting on *base*, its last commit ``HEAD``) rewritten as *steps* say.

    A :class:`PickConflict` for the first commit that does not apply in its new place; ``None``
    where only the rebase can tell or do it.
    """
    if not answers_line_by_line(cwd) or _rebase_does_more(cwd, settings):
        return None
    rows = {row.sha: row for row in read_rewrite_rows(cwd, f"{base}..{stack[-1].sha}")}
    kept = [(commit, action) for commit, action in steps if action != "drop"]
    base_tree = _tree_of(cwd, base)
    if not kept or not base_tree or list(rows) != [c.sha for c in stack]:
        return None
    if any(_beyond_plain_text(rows[commit.sha], action) for commit, action in kept):
        return None
    trees_of = {base: base_tree, **{sha: row.tree for sha, row in rows.items()}}

    def started_empty(index: int) -> bool:
        row = rows[kept[index][0].sha]
        return row.tree == trees_of[row.parents[0]]

    picks = [(rows[commit.sha].parents[0], commit.sha) for commit, _ in kept]
    replay = replay_in_one(cwd, base, base_tree, picks, started_empty)
    if replay is None or (replay.stop and replay.stop.empty):
        return None
    if replay.stop:
        return PickConflict(kept[replay.stop.index][0], replay.stop.files)
    made = _folded([(rows[commit.sha], action) for commit, action in kept], replay.trees)
    below = [base_tree, *(commit.tree for commit in made)]
    if any(commit.folded and commit.tree == under for commit, under in zip(made, below, strict=False)):
        return None  # folded into nothing: the rebase stops there
    return _write(cwd, base, made)


def _tree_of(cwd: Path | str, sha: str) -> str | None:
    """The tree of commit *sha*."""
    asked = git("rev-parse", "-q", "--verify", f"{sha}^{{tree}}", cwd=cwd, check=False)
    return asked.stdout.strip() or None


def _beyond_plain_text(row: RewriteCommit, action: str) -> bool:
    """A commit git would write differently than read here: text that is no UTF-8, or an ``amend!``
    message whose first line the fold leaves out."""
    if action == "fixup-take-message" and row.subject.startswith(("amend!", "fixup!", "squash!")):
        return True
    return any("\ufffd" in text for text in (row.body, *(row.ident_env[key] for key in _AUTHOR)))
