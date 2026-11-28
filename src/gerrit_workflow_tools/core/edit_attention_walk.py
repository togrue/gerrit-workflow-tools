"""Edit-attention walk: load the annotated stack and pick resume/next/first targets.

Builds on :mod:`gerrit_workflow_tools.core.attention_cursor` (cursor storage) and
:mod:`gerrit_workflow_tools.core.attention` (edit-attention reasons).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from gerrit_workflow_tools.core.attention import (
    Attention,
    NoEditAttentionError,
    commit_needs_edit_attention,
    find_commit_by_change_id,
    first_commit_needing_edit_attention,
)
from gerrit_workflow_tools.core.attention_cursor import (
    AttentionCursors,
    CursorAction,
    EditAttentionMode,
    prepare_usable_cursor,
    resolve_edit_attention_target,
)


# Re-export for CLI callers.
__all__ = [
    "CursorStatus",
    "EditTarget",
    "change_id_for_stack_sha",
    "describe_cursor_status",
    "load_edit_attention_stack",
    "resolve_attention_query",
    "resolve_edit_attention_commit",
    "resolve_edit_target",
    "resolve_first_edit_attention_sha",
    "stack_log_commit",
]
from gerrit_workflow_tools.core.gerrit_change_status import LogCommit
from gerrit_workflow_tools.core.run_context import RunContext
from gerrit_workflow_tools.core.stack import Commit, StackSnapshot, get_stack_snapshot
from gerrit_workflow_tools.core.words import counted


if TYPE_CHECKING:
    from gerrit_workflow_tools.core.annotated_stack import AnnotatedStack
    from gerrit_workflow_tools.core.gerrit.stack_resolution import StackCommit


_NO_EDIT_ATTENTION = "no commit needs edit attention (comments to answer, a failed build or a negative vote)"


def _nothing_to_edit(commits: list[LogCommit]) -> NoEditAttentionError:
    """The walk's end, naming what it passed over: comments your drafts answer (your push
    publishes them) and comments waiting on the other side are not edit attention; ``ger log`` shows them."""
    lines = [_NO_EDIT_ATTENTION]
    for reason, what, where in (
        (Attention.DRAFTS_TO_PUBLISH, "drafts to publish", "ger push"),
        (Attention.AWAITING_REPLY, "comments waiting on a reply", "ger show"),
    ):
        passed = [c for c in commits if reason in c.attention_reasons and not commit_needs_edit_attention(c)]
        if passed:
            have = f"{counted(len(passed), 'commit')} {'has' if len(passed) == 1 else 'have'}"
            lines.append(f"{have} {what}: {where}" + (f" {passed[0].short_sha}" if where == "ger show" else ""))
    return NoEditAttentionError("\n".join(lines))


def load_edit_attention_stack(run: RunContext, *, rows: Sequence[Commit] | None = None) -> AnnotatedStack:
    """Load the annotated first-parent stack for edit-attention targeting.

    Does not prompt for upstream; callers that need a configured upstream must
    require it before calling. *rows* are the local stack's commit rows when the caller has
    read them already (``get_stack_snapshot``); they are annotated instead of read again.
    """
    from gerrit_workflow_tools.core.annotated_stack import load_annotated_stack
    from gerrit_workflow_tools.core.git_run import GitError

    stack_view = load_annotated_stack(run, None, rows=rows)
    if not stack_view.commits:
        raise GitError("no commits in stack")
    # A walk over unknown Gerrit state would report "nothing needs attention": not true, just unknown.
    stack_view.require_gerrit()
    return stack_view


def resolve_first_edit_attention_sha(run: RunContext) -> str:
    """Return full SHA of the oldest commit that needs edit attention."""
    stack_view = load_edit_attention_stack(run)
    target = first_commit_needing_edit_attention(stack_view.commits)
    if target is None:
        raise _nothing_to_edit(stack_view.commits)
    return target.sha


def resolve_edit_attention_commit(
    run: RunContext,
    *,
    mode: EditAttentionMode,
    branch: str | None,
    after_change_id: str | None = None,
    update_cursor: bool = True,
    stack_view: AnnotatedStack | None = None,
) -> tuple[LogCommit, list[str]]:
    """Resolve an edit-attention target and optionally advance the attention cursor.

    *stack_view* is the edit-attention stack when the caller has loaded it already.
    """
    stack_view = stack_view if stack_view is not None else load_edit_attention_stack(run)
    notes: list[str] = []
    cursor_change_id: str | None = None
    branch_name = branch or "HEAD"

    if mode != "first":
        prepared = prepare_usable_cursor(
            AttentionCursors.of(run.worktree), branch=branch_name, commits=stack_view.commits, settings=run.settings
        )
        notes.extend(prepared.notes)
        cursor_change_id = prepared.change_id

    target = resolve_edit_attention_target(
        stack_view.commits,
        mode=mode,
        cursor_change_id=cursor_change_id,
        after_change_id=after_change_id,
    )
    if target is None:
        raise _nothing_to_edit(stack_view.commits)

    if update_cursor and target.change_id and branch is not None:
        AttentionCursors.of(run.worktree).move(branch, target.change_id, action=mode, sha=target.sha)

    return target, notes


@dataclass(frozen=True)
class CursorStatus:
    """Snapshot of the attention cursor for display."""

    branch: str
    change_id: str | None
    touched_at: str | None = None
    in_stack: bool | None = None
    edit_attention: bool | None = None
    short_sha: str | None = None
    last_attention_change_id: str | None = None


def describe_cursor_status(run: RunContext, *, branch: str | None) -> CursorStatus:
    """Build a :class:`CursorStatus` for the working branch (may load the stack)."""
    from gerrit_workflow_tools.core.attention_cursor import format_iso_utc

    state = AttentionCursors.of(run.worktree).state()
    last_change_id = state.last.change_id if state.last is not None else None
    branch_name = branch or "HEAD"
    cursor = state.branches.get(branch_name)
    if cursor is None:
        return CursorStatus(branch=branch_name, change_id=None, last_attention_change_id=last_change_id)
    stack_view = load_edit_attention_stack(run)
    found = find_commit_by_change_id(stack_view.commits, cursor.change_id)
    return CursorStatus(
        branch=branch_name,
        change_id=cursor.change_id,
        touched_at=format_iso_utc(cursor.touched_at),
        in_stack=found is not None,
        edit_attention=commit_needs_edit_attention(found) if found else False,
        short_sha=found.short_sha if found else None,
        last_attention_change_id=last_change_id,
    )


def stack_log_commit(run: RunContext, sha: str, *, stack_view: AnnotatedStack | None = None) -> LogCommit | None:
    """The annotated stack's row for *sha*, Gerrit state overlaid; ``None`` when it is not on the stack.

    *stack_view* is the edit-attention stack when the caller has loaded it already.
    """
    view = stack_view if stack_view is not None else load_edit_attention_stack(run)
    return next((c for c in view.commits if c.sha == sha), None)


def change_id_for_stack_sha(run: RunContext, sha: str) -> str | None:
    """Return the Change-Id of *sha* in the annotated stack, if present."""
    matched = stack_log_commit(run, sha)
    return matched.change_id if matched else None


def resolve_attention_query(
    run: RunContext,
    *,
    branch: str | None,
    mode: EditAttentionMode,
    after_changeish: str | None = None,
) -> tuple[LogCommit, list[str]]:
    """Resolve an edit-attention target for read-only queries (``ger show`` / ``ger sha``).

    Does not update the attention cursor. *after_changeish* is optional for ``next``.
    """
    from gerrit_workflow_tools.core.gerrit.change_resolution import ChangeResolutionError
    from gerrit_workflow_tools.core.gerrit.stack_resolution import resolve_stack_changeish

    after_change_id: str | None = None
    stack_view: AnnotatedStack | None = None
    if after_changeish:
        # One read of the local stack: AFTER resolves on it, and the annotated stack overlays it.
        snapshot = get_stack_snapshot(run.cwd, branch, settings=run.settings)
        after = resolve_stack_changeish(
            run.cwd,
            after_changeish,
            service=run.gerrit,
            branch=branch,
            require_in_stack=True,
            stack=snapshot,
        )
        stack_view = load_edit_attention_stack(run, rows=snapshot.commits)
        matched = stack_log_commit(run, after.sha, stack_view=stack_view)
        after_change_id = matched.change_id if matched else None
        if not after_change_id:
            raise ChangeResolutionError("REV has no Change-Id; cannot use --next-attention AFTER")
    return resolve_edit_attention_commit(
        run,
        mode=mode,
        branch=branch,
        after_change_id=after_change_id,
        update_cursor=False,
        stack_view=stack_view,
    )


@dataclass(frozen=True)
class EditTarget:
    """The commit ``ger edit`` stops on, as the annotated stack read it, and the cursor move it earns."""

    sha: str
    row: LogCommit | None
    """Its annotated-stack row: short SHA, subject, Change-Id and the Gerrit status already overlaid,
    so neither the closed-change check nor the messages ask again. ``None`` only for a REV the
    annotated stack does not hold."""
    cursor_action: CursorAction
    """``set`` for a REV named to stop at; otherwise the walk's mode, which chose the commit."""
    stack_change_ids: frozenset[str]
    """The Change-Ids of the stack the target was found in, read before the rebase."""
    snapshot: StackSnapshot
    """The local stack the target was found in: where the rebase starts and what a merge pins."""
    named: StackCommit | None = None
    """The REV given (to stop at, or with ``next`` to walk on from), with its resolution notes."""
    walk_notes: tuple[str, ...] = ()
    """What making the cursor usable did (cleared, adopted)."""

    @property
    def change_id(self) -> str | None:
        return self.row.change_id if self.row else None

    @property
    def statuses(self) -> tuple[str | None, ...]:
        return (self.row.change_status if self.row else None,)


def resolve_edit_target(
    run: RunContext, *, branch: str | None, rev: str | None, first: bool = False, walk_next: bool = False
) -> EditTarget:
    """The commit ``ger edit`` stops on: *rev*, or the attention walk's choice (*first*, *walk_next*, else resume).

    With *walk_next*, *rev* is where the walk goes on from. The stack is read once: *rev* resolves
    on the local stack snapshot, the annotated stack overlays its rows rather than reading them
    again, and the rebase starts from it. The cursor is not moved: the caller does, once the rebase
    reached the commit.
    """
    from gerrit_workflow_tools.core.gerrit.stack_resolution import resolve_stack_changeish
    from gerrit_workflow_tools.core.git_run import GitError

    snapshot = get_stack_snapshot(run.cwd, branch, settings=run.settings)
    named = None
    if rev is not None:
        named = resolve_stack_changeish(
            run.cwd, rev, service=run.gerrit, branch=branch, require_in_stack=True, stack=snapshot
        )
    stack_view = load_edit_attention_stack(run, rows=snapshot.commits)
    change_ids = frozenset(r.change_id for r in stack_view.rows if r.change_id)

    if named is not None and not walk_next and not first:
        row = stack_log_commit(run, named.sha, stack_view=stack_view)
        return EditTarget(named.sha, row, "set", change_ids, snapshot, named=named)
    after_change_id = None
    if named is not None and walk_next:
        after = stack_log_commit(run, named.sha, stack_view=stack_view)
        after_change_id = after.change_id if after else None
        if not after_change_id:
            raise GitError("REV has no Change-Id; cannot use --next AFTER")
    mode: EditAttentionMode = "first" if first else "next" if walk_next else "resume"
    target, notes = resolve_edit_attention_commit(
        run, mode=mode, branch=branch, after_change_id=after_change_id, update_cursor=False, stack_view=stack_view
    )
    return EditTarget(target.sha, target, mode, change_ids, snapshot, named=named, walk_notes=tuple(notes))
