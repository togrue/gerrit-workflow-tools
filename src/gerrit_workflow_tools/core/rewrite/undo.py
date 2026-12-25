"""Taking a rewrite of the **local stack** back: the one just made (:func:`undo_rewrite`), or, from the
**operation log**, the last one and then the ones before it (:class:`OperationLog`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gerrit_workflow_tools.core.git.run import commit_sha_or_none, git
from gerrit_workflow_tools.core.git.state import checked_out_branch_name
from gerrit_workflow_tools.core.rewrite._operations import Operation, read_operations
from gerrit_workflow_tools.core.rewrite.rebase_next_step import rebase_refusal
from gerrit_workflow_tools.core.rewrite.reorder import ReorderRefusal, refuse_unless_on_the_branch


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


@dataclass(frozen=True)
class OperationLog:
    """The rewrites ger logged on one branch, newest first."""

    branch: str
    operations: tuple[Operation, ...]

    @classmethod
    def read(cls, cwd: Path | str, branch: str | None) -> OperationLog:
        """The operation log of *branch*; an empty one on a detached ``HEAD`` no branch stands for (``None``)."""
        return cls(branch or "HEAD", tuple(read_operations(cwd, branch)) if branch else ())

    def undoable(self, head: str | None) -> Operation | None:
        """The operation that left the branch on *head*: the one an undo there takes back.

        After an undo that is the operation before it, so undoing again goes one further back.
        """
        return next((op for op in self.operations if op.new_head == head), None)

    def undo(self, cwd: Path | str) -> Operation:
        """Take back the operation that left the checked-out branch where it is; returns it.

        Raises :class:`ReorderRefusal`, with nothing changed, when there is none, during a rebase, on a
        detached ``HEAD``, or when uncommitted changes are in the way.
        """
        refuse_unless_on_the_branch(cwd)
        head = commit_sha_or_none(cwd, "HEAD") or ""
        operation = self.undoable(head)
        if operation is None:
            if not self.operations:
                raise ReorderRefusal(f"nothing to undo: ger has not rewritten {self.branch}")
            last = self.operations[0]
            if head == self.operations[-1].old_head:
                raise ReorderRefusal(
                    f"nothing more to undo: {self.branch} is as it was before ger's oldest logged rewrite"
                )
            raise ReorderRefusal(
                f"{self.branch} has moved since the last rewrite ger made ({last.what}), so there is no step to take "
                f"back; that rewrite started from {last.old_head[:9]}, `git diff {last.old_head[:9]}` compares with it"
            )
        undo_rewrite(cwd, head, operation.old_head)
        return operation
