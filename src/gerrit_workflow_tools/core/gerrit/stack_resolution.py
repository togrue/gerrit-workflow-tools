"""Changeish to a commit of the **local stack**: the one path every stack-rewriting command takes."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.gerrit._resolution import local_sibling_note, shadowed_change_note
from gerrit_workflow_tools.core.gerrit.change_resolution import (
    ChangeAmbiguousError,
    ChangeResolutionError,
    LocalSibling,
    Resolution,
    commit_or_change,
    format_local_sibling_note,
    parse_changeish,
    prefix_as_rev,
    resolve_changeish,
    stack_context_or_none,
)
from gerrit_workflow_tools.core.gerrit.change_view import ChangeView
from gerrit_workflow_tools.core.git.run import commit_sha_or_none
from gerrit_workflow_tools.core.stack.changeish import (
    Changeish,
    not_in_stack_message,
    unresolved_change_message,
)
from gerrit_workflow_tools.core.stack.local_stack import StackSnapshot, get_stack_snapshot


if TYPE_CHECKING:
    from gerrit_workflow_tools.core.gerrit.changes import ChangeApi
    from gerrit_workflow_tools.core.gerrit.service import GerritService


class ChangeNotInStackError(ChangeResolutionError):
    """The changeish names a change, but no commit of the local stack carries it."""


@dataclass(frozen=True)
class StackCommit:
    """A changeish resolved to a commit on the **local stack**.

    *resolution* is present only when Gerrit was actually consulted to get there. A
    **Change-Id**, **triplet** or git rev is matched against the stack offline, so there is
    nothing for Gerrit to have narrowed and nothing to report.
    """

    sha: str
    resolution: Resolution | None = None
    note: str | None = None
    """Set when the changeish named a **sibling**: a change on another branch than the one this
    commit pushes to. The command still acts on this commit (spec §4), and says so."""


def _stack_commit(
    local_stack: Callable[[], StackSnapshot], raw: str, sha: str, *, require_in_stack: bool
) -> StackCommit:
    """Wrap *sha*, which *raw* named, optionally insisting it is one of the **local stack**'s commits."""
    if require_in_stack and sha not in {c.sha for c in local_stack().commits}:
        raise ChangeResolutionError(not_in_stack_message(raw, sha))
    return StackCommit(sha=sha)


_FULL_SHA = re.compile(r"[0-9a-fA-F]{40}")


def _full_sha_in(stack: StackSnapshot, ref: str) -> str | None:
    """The stack commit *ref* is the full id of, else ``None``."""
    if not _FULL_SHA.fullmatch(ref):
        return None
    return next((c.sha for c in stack.commits if c.sha == ref.lower()), None)


def resolve_to_stack_sha(  # noqa: C901, PLR0913
    ref: str,
    *,
    cwd: Path | str | None,
    settings: Settings,
    branch: str | None = None,
    service: GerritService | None = None,
    require_in_stack: bool = False,
    stack: StackSnapshot | None = None,
    changes: ChangeApi | None = None,
) -> StackCommit:
    """Resolve a changeish to a full SHA on the current local stack.

    Never fetches. Kinds that carry a Change-Id resolve without touching the network; kinds
    that address a change by number cost one Gerrit round trip to learn the id first.

    *service* is asked only on the paths that genuinely need Gerrit, and it builds its client
    on first use, so a ``refs/changes/…`` ref the repository already has needs no Gerrit
    configuration to use.

    *require_in_stack* additionally insists the answer is a commit *in* the stack. Commands
    that rewrite a stack commit (``ger edit``, ``ger reword``, ``ger fix``) want that; the one
    that takes a commit to rebase *from* (``ger rebase``) does not, because its argument is
    normally below the stack.

    *stack* is the local stack when the caller has loaded it already; else it is loaded here,
    and only on the paths that need it.

    *changes* (the service's :class:`ChangeApi`) is set by a caller that wants Gerrit asked
    through the cache, as ``ger show`` does; without it Gerrit is asked directly.
    """

    def local_stack() -> StackSnapshot:
        return stack if stack is not None else get_stack_snapshot(cwd, branch, settings=settings)

    if stack is not None and (known := _full_sha_in(stack, ref)):
        return StackCommit(sha=known)  # the stack read names it already: nothing to ask git
    parsed, sha = commit_or_change(cwd, prefix_as_rev(parse_changeish(ref), local_stack))

    if sha is not None:
        found = _stack_commit(local_stack, parsed.raw, sha, require_in_stack=require_in_stack)
        return replace(found, note=shadowed_change_note(parsed.raw, sha) if parsed.as_change() else None)

    if parsed.kind == "change-ref":
        # A refs/changes ref you already have is just a git ref. Asking Gerrit to translate a
        # ref the repository can resolve on its own would be a round trip for nothing.
        local = commit_sha_or_none(cwd, parsed.raw)
        if local is not None:
            return _stack_commit(local_stack, parsed.raw, local, require_in_stack=require_in_stack)

    # A Change-Id or triplet already carries the id, so the stack can be searched offline.
    # The remaining kinds address a change by number, so Gerrit has to name the id first.
    change_id = parsed.change_id
    resolution: Resolution | None = None
    if change_id is None:
        if service is None:
            raise ChangeResolutionError(f"cannot resolve {parsed.kind!r} to a stack commit without a Gerrit client")
        resolution = resolve_changeish(
            parsed.raw,
            client=service.rest,
            cwd=cwd,
            settings=settings,
            branch=branch,
            explicit_target=True,
            changes=changes,
        )
        if resolution.selected is None:
            raise ChangeResolutionError(unresolved_change_message(parsed.raw))
        change_id = resolution.selected.change_id

    # Searching the stack for the Change-Id already guarantees membership, so this path needs
    # no separate require_in_stack check.
    matches = local_stack().carrying(change_id)
    if not matches:
        raise ChangeNotInStackError(not_in_stack_message(parsed.raw))
    if len(matches) > 1:
        shorts = [c.short_sha for c in matches]
        raise ChangeAmbiguousError(
            f"ambiguous Change-Id {change_id} in stack ({', '.join(shorts)})",
            alternatives=[],
        )
    sha = matches[0].sha
    if resolution is not None:
        return StackCommit(sha=sha, resolution=resolution, note=format_local_sibling_note(resolution))
    return StackCommit(sha=sha, note=_triplet_sibling_note(parsed, sha, cwd=cwd, branch=branch, settings=settings))


def resolve_range_endpoint(
    ref: str, *, cwd: Path | str, settings: Settings, branch: str | None, service: GerritService
) -> str:
    """Resolve a ``ger show`` range endpoint to a local commit SHA.

    As :func:`resolve_to_stack_sha` (asking Gerrit through the cache), except that a change no
    stack commit carries, normally a merged change below the stack, resolves to its current
    patchset's commit when the repository has it. Only then is Gerrit asked about a Change-Id.
    """
    try:
        return resolve_to_stack_sha(
            ref, cwd=cwd, settings=settings, branch=branch, service=service, changes=service.changes
        ).sha
    except ChangeNotInStackError:
        resolution = resolve_changeish(
            ref.strip(),
            client=service.rest,
            cwd=cwd,
            settings=settings,
            branch=branch,
            explicit_target=True,
            changes=service.changes,
        )
        if resolution.selected is not None:
            rev = ChangeView.from_payload(service.changes.get(resolution.selected.triplet)).current_revision
            if rev is not None and (below := commit_sha_or_none(cwd, rev)) is not None:
                return below
        raise


def _triplet_sibling_note(
    parsed: Changeish, sha: str, *, cwd: Path | str | None, branch: str | None, settings: Settings
) -> str | None:
    """The sibling note for a **triplet** naming another branch than the one *sha* pushes to. Offline."""
    if parsed.kind != "triplet" or parsed.branch is None:
        return None
    stack = stack_context_or_none(cwd, branch, settings)
    if stack is None or (parsed.project, parsed.branch) == (stack.project, stack.push_branch):
        return None
    return local_sibling_note(LocalSibling(sha=sha, branch=stack.push_branch), branch=parsed.branch)


def resolve_stack_changeish(  # noqa: PLR0913
    cwd: Path | str | None,
    ref: str,
    *,
    service: GerritService,
    branch: str | None = None,
    require_in_stack: bool = False,
    stack: StackSnapshot | None = None,
) -> StackCommit:
    """Resolve *ref* to a stack commit the way every stack-rewriting command should.

    The single entry point for ``ger fix``, ``ger edit``, ``ger reword`` and ``ger rebase``.

    *service* is only asked when *ref* names a change Gerrit has to look up; a purely local
    resolution never builds its client, so ``ger.webUrl`` stays irrelevant to it. The stack
    is *branch*'s, by default the working branch of the service's run.
    """
    return resolve_to_stack_sha(
        ref,
        cwd=cwd,
        settings=service.settings,
        branch=branch if branch is not None else service.repo.working_branch,
        service=service,
        require_in_stack=require_in_stack,
        stack=stack,
    )
