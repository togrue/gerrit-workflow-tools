"""The fetched remote-tracking tip of the Gerrit target branch: what ``ger rebase --onto-remote``
rebases onto and what ``ger push`` checks the stack is linear on."""

from __future__ import annotations

import logging
from pathlib import Path

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.git_run import GitError, git, git_out
from gerrit_workflow_tools.core.git_state import current_branch, effective_gerrit_destination_branch


logger = logging.getLogger(__name__)


def head_is_linear_on_remote_gerrit_target(
    cwd: Path | str | None,
    branch: str | None = None,
    *,
    head: str = "HEAD",
    settings: Settings,
) -> tuple[bool, str]:
    """Return whether *head* contains the remote target tip (linear stack).

    After ``git fetch``, this is equivalent to ``merge-base(head, R) == R`` for *R* the target tip, and to
    ``git merge-base --is-ancestor R head`` (the fetched target tip must be an ancestor of *head*).

    Returns ``(ok, onto_ref)`` where *onto_ref* is the symbolic remote ref (e.g. ``origin/main``).
    """
    onto = resolve_rebase_onto_remote_ref(cwd, branch, settings=settings)
    p = git("merge-base", "--is-ancestor", onto, head, cwd=cwd, check=False)
    ok = p.returncode == 0
    logger.debug(
        "head_is_linear_on_remote_gerrit_target: onto=%r linear=%s (merge-base --is-ancestor rc=%s)",
        onto,
        ok,
        p.returncode,
    )
    return (ok, onto)


def _remote_tracking_ref(remote_name: str, target: str) -> str:
    """The ref ``ger rebase --onto-remote`` tries for the upstream *target*.

    Accepts a bare branch name (``dev`` → ``<remote>/dev``) or an existing remote-tracking
    form (``origin/dev``) without doubling the remote (``origin/origin/dev``).
    ``refs/remotes/origin/dev`` is normalized to ``origin/dev``.
    """
    ref = target.strip().removeprefix("refs/remotes/")
    return ref if "/" in ref else f"{remote_name}/{ref}"


def resolve_rebase_onto_remote_ref(cwd: Path | str | None, branch: str | None = None, *, settings: Settings) -> str:
    """
    Return a ref accepted by ``git rebase -i <ref>`` for rebasing onto the **latest fetched**
    remote-tracking tip of the configured Gerrit target branch (e.g. ``origin/main``).

    Uses the same effective Gerrit destination as :func:`effective_gerrit_destination_branch`
    (upstream when its remote is ``ger.remote``). There is no fallback to
    ``<ger.remote>/main`` when upstream is unavailable.
    """
    b = branch or current_branch(cwd)
    remote_name = settings.gerrit_remote
    eff = effective_gerrit_destination_branch(cwd, b, settings=settings)
    if not eff:
        raise GitError(
            f"No Gerrit destination branch for `ger rebase --onto-remote` on branch {b!r}. "
            f"Set upstream to a branch on `{remote_name}` (ger.remote), "
            f"e.g. `git branch --set-upstream-to={remote_name}/<branch>` after `git fetch`. "
            f"Fetch so `refs/remotes/{remote_name}/<branch>` exists."
        )

    ref = _remote_tracking_ref(remote_name, eff)
    logger.debug("resolve_rebase_onto_remote_ref: branch=%r remote=%r effective=%r ref=%s", b, remote_name, eff, ref)
    if git("rev-parse", "--verify", ref, cwd=cwd, check=False).returncode == 0:
        return ref

    hint = (
        f"Fetch from your Gerrit remote (`ger.remote`, often `{remote_name}`), e.g. "
        f"`git fetch {remote_name}` so `refs/remotes/{remote_name}/<branch>` exists."
    )
    raise GitError(f"No remote-tracking ref found for `ger rebase --onto-remote` (tried {ref}). {hint}")


def git_or_none(cwd: Path, *args: str) -> str | None:
    """``git_out`` of *args*, or ``None`` where git refuses."""
    try:
        return git_out(*args, cwd=cwd)
    except GitError:
        return None


_REBASE_HINT = "Hint: run `ger rebase --onto-remote` to replay your commits on top of the latest target branch."


def rebase_check(
    cwd: Path,
    branch: str,
    *,
    policy: str,
    no_rebase_check: bool,
    settings: Settings,
) -> tuple[str | None, tuple[str, ...]]:
    if no_rebase_check or policy == "ignore-not-rebased":
        return None, ()
    remote_name = settings.gerrit_remote
    try:
        git("fetch", remote_name, cwd=cwd)
    except GitError as exc:
        return None, (f"warning: could not fetch `{remote_name}`; skipping remote rebase check: {exc}",)
    try:
        ok, onto = head_is_linear_on_remote_gerrit_target(cwd, branch, head=branch, settings=settings)
    except GitError as exc:
        return None, (f"warning: could not compare HEAD to remote target; skipping remote rebase check: {exc}",)
    if ok:
        return None, ()
    message = (
        "Local HEAD is not based directly on the current Gerrit target branch after fetch "
        f"({_rebase_detail(cwd, branch, onto)}). {_REBASE_HINT}"
    )
    if policy == "error-not-rebased":
        return f"error: {message}", ()
    return None, (f"warning: {message}",)


def _rebase_detail(cwd: Path, head: str, onto: str) -> str:
    short_onto = (
        git_or_none(cwd, "rev-parse", "--abbrev-ref", onto) or git_or_none(cwd, "rev-parse", "--short", onto) or onto
    )
    tip = git_or_none(cwd, "rev-parse", "--short", onto)
    fork = git_or_none(cwd, "merge-base", head, onto)
    fork_s = git_or_none(cwd, "rev-parse", "--short", fork) if fork else None
    if tip and fork_s:
        return (
            f"tip of `{short_onto}` ({tip}) is not an ancestor of HEAD "
            f"(fork at {fork_s}; rebase onto the fetched target to linearize)"
        )
    return f"tip of `{short_onto}` is not an ancestor of HEAD"
