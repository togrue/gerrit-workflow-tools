"""The **operation log**: every rewrite of a local stack ger made, kept in git so it can be taken back.

One ref per operation, ``refs/ger/oplog/<time>``, on a commit whose parents are the branch before
and after: git keeps both for as long as the ref is there. The commit's subject says what was
done, its body which branch it was done to. The refs are shared by every worktree of the repository.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from gerrit_workflow_tools.core.git.run import git


OPLOG_PREFIX = "refs/ger/oplog/"
KEPT = 100
"""Operations kept, over all branches: each one keeps the commits it replaced."""

_BRANCH = "Branch: "
_IDENT = {
    "GIT_AUTHOR_NAME": "ger",
    "GIT_AUTHOR_EMAIL": "ger@localhost",
    "GIT_COMMITTER_NAME": "ger",
    "GIT_COMMITTER_EMAIL": "ger@localhost",
}


@dataclass(frozen=True)
class Operation:
    """One rewrite: what it did to *branch*, whose head it moved from *old_head* to *new_head*."""

    what: str
    branch: str
    old_head: str
    new_head: str
    when: int
    """Seconds since the epoch."""


def record_operation(cwd: Path | str, what: str, branch: str | None, old_head: str, new_head: str) -> None:
    """Log that *what* moved *branch* from *old_head* to *new_head*; nothing when it did not move, or
    on a detached ``HEAD``. The rewrite is done by now: a git that refuses costs only its undo."""
    if old_head == new_head or not old_head or not branch or branch == "HEAD":
        return
    message = f"{what}\n\n{_BRANCH}{branch}\n"
    args = ("commit-tree", f"{new_head}^{{tree}}", "-p", old_head, "-p", new_head, "-F", "-")
    made = git(*args, cwd=cwd, env=_IDENT, input=message, check=False)
    if made.returncode != 0:
        return
    # Zero-padded, so the refs sort by time.
    git("update-ref", f"{OPLOG_PREFIX}{time.time_ns():020d}", made.stdout.strip(), cwd=cwd, check=False)
    refs = git("for-each-ref", "--format=%(refname)", OPLOG_PREFIX, cwd=cwd, check=False).stdout.split()
    if old := refs[:-KEPT]:
        git("update-ref", "--stdin", cwd=cwd, check=False, input="".join(f"delete {ref}\n" for ref in old))


def read_operations(cwd: Path | str, branch: str) -> list[Operation]:
    """The operations logged on *branch*, newest first, from one ``git for-each-ref``."""
    fmt = "%(parent)%00%(committerdate:unix)%00%(contents:subject)%00%(contents:body)"
    listed = git("for-each-ref", "--sort=-refname", f"--format={fmt}", OPLOG_PREFIX, cwd=cwd, check=False)
    found = []
    for line in listed.stdout.splitlines():
        fields = line.split("\0")
        if len(fields) != 4 or fields[3] != f"{_BRANCH}{branch}":  # the blank line that ends a body
            continue
        old_head, new_head = fields[0].split()
        found.append(Operation(fields[2], branch, old_head, new_head, int(fields[1])))
    return found
