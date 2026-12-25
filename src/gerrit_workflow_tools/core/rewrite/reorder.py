"""Rewriting the **local stack**: reorder, fold or drop its commits — or nothing at all.

All or nothing: the branch is either as asked or exactly as it was. The new stack is built in the
object store (:mod:`~gerrit_workflow_tools.core.rewrite._new_chain`), so a rewrite that conflicts is
refused before anything is touched, and one that applies is put on the branch in one step.
Where that cannot be done (uncommitted changes to carry along, a hook the rebase runs, an older
git), ``git rebase -i`` does it, aborted when it conflicts, with this module as the sequence
editor (``python -m gerrit_workflow_tools.core.rewrite.reorder``), which only writes the prepared todo.

A merge commit cannot be replayed by ``git rebase``: it and every commit below it stay where
they are, and the rewrite starts on top of it. The commits the merge brings in are never walked.

The stack stays on the commit it sits on: an upstream that has moved on is not rebased onto
(:func:`~gerrit_workflow_tools.core.stack.local_stack.rewrite_base`).

Folding never merges two commit messages: a message with two **Change-Id** footers is not a
Gerrit change. One of the two messages survives whole, and with it its Change-Id.
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.git.editor import module_editor_command
from gerrit_workflow_tools.core.git.run import commit_sha_or_none, git
from gerrit_workflow_tools.core.git.state import checked_out_branch_name
from gerrit_workflow_tools.core.git.tracked_changes import tracked_changes
from gerrit_workflow_tools.core.rewrite._new_chain import build_new_chain
from gerrit_workflow_tools.core.rewrite.preview import PickConflict, PreviewUnavailable, first_conflict
from gerrit_workflow_tools.core.rewrite.rebase_next_step import rebase_refusal
from gerrit_workflow_tools.core.rewrite.rebase_state import unmerged_paths
from gerrit_workflow_tools.core.rewrite.refusal import submodule_refusal, uncommitted_changes_refusal
from gerrit_workflow_tools.core.stack.local_stack import Commit, get_stack_snapshot, pinned_count, rewrite_base
from gerrit_workflow_tools.core.usage import Refusal


TODO_ENV = "GER_REORDER_TODO"

StepAction = Literal["pick", "fixup", "fixup-take-message", "drop"]
"""What happens to one commit: kept; folded into the commit below it, keeping that commit's
message (``fixup``) or its own (``fixup-take-message``); or removed."""

STEP_ACTIONS: tuple[StepAction, ...] = ("pick", "fixup", "fixup-take-message", "drop")

_TODO_WORD: dict[StepAction, str] = {
    "pick": "pick",
    "fixup": "fixup",
    "fixup-take-message": "fixup -C",
    "drop": "drop",
}


class ReorderRefusal(Refusal):
    """The stack was left as it was: the request, the worktree, or a conflict stands in the way."""

    reason: str | None = None
    """A word for a refusal the caller can do something about, beside the message for the user."""


class UncommittedChanges(ReorderRefusal):
    """Uncommitted changes are in the way; the rewrite can stash them (``autostash``) and try again."""

    reason = "uncommitted-changes"


@dataclass(frozen=True)
class StackStep:
    """One line of a stack rewrite: a commit (full or abbreviated id) and what happens to it."""

    sha: str
    action: StepAction = "pick"


@dataclass(frozen=True)
class StackRewrite:
    """A finished rewrite: the new stack, and where the branch was, to go back to."""

    commits: list[Commit]
    previous_head: str
    stash_kept: bool = False
    """The uncommitted changes stashed for the rewrite did not go back on cleanly: they are in ``git stash``."""


def refuse_unless_on_the_branch(cwd: Path | str) -> None:
    """Asked before the steps are read: off the branch, ``HEAD`` is not the stack the caller was shown."""
    if refusal := rebase_refusal(cwd):
        raise ReorderRefusal(refusal)
    if checked_out_branch_name(cwd) is None:
        raise ReorderRefusal("HEAD is detached; check out the branch whose stack you want to rewrite")


def _refuse_unless_ready(cwd: Path | str, *, autostash: bool) -> bool:
    """Whether there are uncommitted changes, which *autostash* lets through."""
    if refusal := rebase_refusal(cwd):
        raise ReorderRefusal(refusal)
    # Asked before uncommitted changes, and whatever autostash says: alone, a submodule change is
    # nothing the autostash saves. With other tracked changes the autostash would save a staged one
    # with the index, but what the replay and the unstash make of it is not pinned down, so it is
    # refused all the same.
    changes = tracked_changes(cwd)
    if refusal := submodule_refusal(cwd, changes=changes):
        raise ReorderRefusal(refusal)
    if not autostash and (refusal := uncommitted_changes_refusal(cwd, changes)):
        raise UncommittedChanges(refusal)
    return bool(changes.files or changes.replaced_submodules)


def _resolve_steps(  # noqa: C901
    stack: Sequence[Commit], steps: Sequence[StackStep], pinned: int = 0
) -> list[tuple[Commit, StepAction]]:
    """*steps* against the stack: each commit named exactly once, and nothing folded into thin air.

    The lowest *pinned* commits (up to the newest merge) must stay where they are, as they are.
    """
    resolved: list[tuple[Commit, StepAction]] = []
    for step in steps:
        matches = [c for c in stack if step.sha and c.sha.startswith(step.sha.lower())]
        if not matches:
            raise ReorderRefusal(
                f"{step.sha[:12]!r} is not a commit of the local stack (the stack may have changed: reload it)"
            )
        if len(matches) > 1:
            raise ReorderRefusal(
                f"{step.sha!r} names {len(matches)} commits of the local stack; give more of the commit id"
            )
        if step.action not in STEP_ACTIONS:
            raise ReorderRefusal(f"unknown action {step.action!r}; use one of {', '.join(STEP_ACTIONS)}")
        resolved.append((matches[0], step.action))
    if len(resolved) != len(stack) or {c.sha for c, _ in resolved} != {c.sha for c in stack}:
        raise ReorderRefusal(
            f"the rewrite must name each of the {len(stack)} local stack commits once "
            "(the stack may have changed: reload it)"
        )
    if pinned:
        merge = stack[pinned - 1]
        for (commit, action), there in zip(resolved[:pinned], stack[:pinned], strict=True):
            if commit.sha != there.sha or action != "pick":
                raise ReorderRefusal(
                    f'"{there.subject}" is at or below the merge commit "{merge.subject}" ({merge.short_sha}), '
                    "which git rebase cannot replay: it stays where it is; rewrite it by hand with ger rebase"
                )
    kept = [(commit, action) for commit, action in resolved[pinned:] if action != "drop"]
    if kept and kept[0][1] != "pick":
        if pinned:
            merge = stack[pinned - 1]
            raise ReorderRefusal(
                f'"{kept[0][0].subject}" cannot be folded into the merge commit "{merge.subject}" ({merge.short_sha})'
            )
        raise ReorderRefusal(f'"{kept[0][0].subject}" is the lowest commit: there is nothing below to fold it into')
    return resolved


def _does_not_apply(commit: Commit | None, files: Sequence[str] = ()) -> ReorderRefusal:
    where = f'"{commit.subject}" ({commit.short_sha})' if commit else "a commit"
    conflict = f" (conflict in {', '.join(files)})" if files else ""
    return ReorderRefusal(f"{where} does not apply in its new place{conflict}; the stack was left as it was")


def _git_reason(output: str | None) -> str:
    """The line of git's output that says why: its first ``fatal:`` or ``error:``, else its last line."""
    lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
    reason = next((line for line in lines if line.startswith(("fatal:", "error:"))), lines[-1] if lines else "")
    return reason or "no reason given"


def _preview(cwd: Path | str, base: str, picks: Sequence[Commit], stack: Sequence[Commit]) -> PickConflict | None:
    try:
        return first_conflict(cwd, base, picks, stack)
    except PreviewUnavailable:
        return None  # an older git: the rebase below finds out, and is aborted


def _stash_tip(cwd: Path | str) -> str:
    return git("rev-parse", "-q", "--verify", "refs/stash", cwd=cwd, check=False).stdout.strip()


def _put_on_branch(cwd: Path | str, new_head: str) -> bool:
    """Move the branch, the index and the files that differ to *new_head*; ``False``, nothing moved,
    when git will not (an untracked file is in the way): the rebase then says why."""
    env = {"GIT_REFLOG_ACTION": "ger rewrite"}
    return (
        git("reset", "--keep", "-q", "--no-recurse-submodules", new_head, cwd=cwd, env=env, check=False).returncode == 0
    )


def _rebase(cwd: Path | str, base: str, steps: Sequence[tuple[Commit, StepAction]], *, autostash: bool) -> bool:
    """*steps* replayed onto *base* by ``git rebase -i``, aborted when it stops.

    Returns whether the changes stashed for it are still in ``git stash``.
    """
    with tempfile.TemporaryDirectory(prefix="ger-reorder-") as tmp:
        todo = Path(tmp) / "todo"
        todo.write_text("".join(f"{_TODO_WORD[action]} {c.sha}\n" for c, action in steps), encoding="utf-8")
        env = {
            "GIT_SEQUENCE_EDITOR": module_editor_command("gerrit_workflow_tools.core.rewrite.reorder"),
            "GIT_EDITOR": "true",
            TODO_ENV: str(todo),
        }
        stash_before = _stash_tip(cwd) if autostash else ""
        stash = "--autostash" if autostash else "--no-autostash"
        done = git("rebase", "-i", "--no-autosquash", stash, base, cwd=cwd, env=env, check=False)
    if done.returncode != 0:
        stopped_at = git("rev-parse", "-q", "--verify", "REBASE_HEAD", cwd=cwd, check=False).stdout.strip()
        conflicted = unmerged_paths(cwd)
        git("rebase", "--abort", cwd=cwd, check=False)
        if not conflicted:
            # Not a conflict: git refused for a reason of its own (a hook, no committer identity).
            raise ReorderRefusal(
                f"git rebase failed: {_git_reason(done.stderr or done.stdout)}; the stack was left as it was"
            )
        raise _does_not_apply(next((c for c, _ in steps if c.sha == stopped_at), None), conflicted)
    # Git leaves a stash that conflicts with the rewritten commits where it is, and says so only in words.
    return autostash and _stash_tip(cwd) != stash_before


def rewrite_stack(
    cwd: Path | str, steps: Sequence[StackStep], *, settings: Settings, autostash: bool = False
) -> StackRewrite:
    """Rewrite the local stack of the checked-out branch as *steps* say (oldest first).

    Raises :class:`ReorderRefusal`, with the branch untouched, when *steps* do not cover the
    stack, the worktree is not clean (:class:`UncommittedChanges`), or a commit does not apply
    in its new place. With *autostash*, uncommitted changes to tracked files are stashed for
    the rewrite and put back after it, or after its refusal.
    """
    refuse_unless_on_the_branch(cwd)
    snapshot = get_stack_snapshot(cwd, settings=settings)
    head = commit_sha_or_none(cwd, "HEAD") or ""
    pinned = pinned_count(cwd, snapshot.commits)
    resolved = _resolve_steps(snapshot.commits, steps, pinned)
    if [(c.sha, action) for c, action in resolved] == [(c.sha, "pick") for c in snapshot.commits]:
        return StackRewrite(list(snapshot.commits), head)
    dirty = _refuse_unless_ready(cwd, autostash=autostash)
    # Only what is above the newest merge is replayed, onto that merge; else the stack, where it sits.
    base = rewrite_base(cwd, snapshot, pinned)
    movable, replayed = snapshot.commits[pinned:], resolved[pinned:]
    chain = None if dirty else build_new_chain(cwd, base, movable, replayed, settings=settings)
    if isinstance(chain, PickConflict):
        raise _does_not_apply(chain.commit, chain.files)
    stash_kept = False
    if chain is None or not _put_on_branch(cwd, chain):
        kept = [commit for commit, action in replayed if action != "drop"]
        if conflict := _preview(cwd, base, kept, movable):
            raise _does_not_apply(conflict.commit, conflict.files)
        stash_kept = _rebase(cwd, base, replayed, autostash=autostash)
    commits = list(get_stack_snapshot(cwd, settings=settings).commits)
    return StackRewrite(commits, head, stash_kept=stash_kept)


def fold_fixup(cwd: Path | str, target: Commit, *, settings: Settings) -> tuple[StackRewrite, Commit]:
    """Fold the fixup at the stack's tip into *target* right away, as ``git rebase --autosquash`` would.

    Uncommitted changes are stashed for it and put back. Returns the rewrite and the folded commit.
    Raises :class:`ReorderRefusal`, the stack as it was, where :func:`rewrite_stack` would.
    """
    stack = get_stack_snapshot(cwd, settings=settings).commits
    order = [StackStep(c.sha) for c in stack[:-1]]
    at = next((i for i, c in enumerate(stack) if c.sha == target.sha), None)
    if at is None:
        raise ReorderRefusal(f"{target.short_sha} is no longer in the local stack")
    steps = [*order[: at + 1], StackStep(stack[-1].sha, "fixup"), *order[at + 1 :]]
    rewrite = rewrite_stack(cwd, steps, settings=settings, autostash=True)
    return rewrite, rewrite.commits[at]


def undo_rewrite(cwd: Path | str, rewrite_head: str, previous_head: str) -> None:
    """Put the branch back on *previous_head*, if it still is where the rewrite left it.

    Refuses once anything was committed on top, and keeps uncommitted edits (``reset --keep``).
    """
    if commit_sha_or_none(cwd, "HEAD") != commit_sha_or_none(cwd, rewrite_head):
        raise ReorderRefusal("the branch has moved since the rewrite; undo it by hand from the reflog")
    if commit_sha_or_none(cwd, previous_head) is None:
        raise ReorderRefusal(f"{previous_head[:12]} is not a commit here")
    if rebase_refusal(cwd) or checked_out_branch_name(cwd) is None:
        raise ReorderRefusal("a rebase or `git am` is in progress, or HEAD is detached; nothing was undone")
    back = git("reset", "--keep", "-q", previous_head, cwd=cwd, check=False)
    if back.returncode != 0:
        raise ReorderRefusal("your uncommitted changes are in the way of the undo; nothing was changed")


def main(argv: list[str] | None = None) -> int:
    """``GIT_SEQUENCE_EDITOR`` entry: replace git's todo with the prepared one."""
    args = sys.argv if argv is None else argv
    prepared = os.environ.get(TODO_ENV)
    if len(args) < 2 or not prepared:
        return 1
    Path(args[1]).write_text(Path(prepared).read_text(encoding="utf-8"), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
