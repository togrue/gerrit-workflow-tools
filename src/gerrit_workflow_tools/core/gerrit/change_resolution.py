"""Shared Gerrit changeish classification, stack context, and resolution."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from gerrit_workflow_tools.core.change_id import extract_valid_change_id
from gerrit_workflow_tools.core.changeish import (
    Changeish,
    ChangeishKind,
    not_in_stack_message,
    parse,
    unresolved_change_message,
    unresolved_rev_message,
)
from gerrit_workflow_tools.core.config import ConfigError, Settings
from gerrit_workflow_tools.core.gerrit.direct_address import fetch_addressed_change
from gerrit_workflow_tools.core.gerrit.narrowing import narrow_matches
from gerrit_workflow_tools.core.gerrit.resolution import (
    ChangeAmbiguousError,
    LocalSibling,
    Resolution,
    SelectedChange,
    SelectedReason,
    format_local_sibling_note,
    format_resolution_note,
    local_sibling_note,
    shadowed_change_note,
)
from gerrit_workflow_tools.core.gerrit.rest import (
    LIGHT_QUERY_OPTIONS,
    GerritRest,
    GerritUnavailableError,
)
from gerrit_workflow_tools.core.gerrit.stack_context import (
    ChangeResolutionError,
    StackContext,
    resolve_stack_context,
)
from gerrit_workflow_tools.core.git_run import GitError, commit_sha_or_none
from gerrit_workflow_tools.core.stack import Commit, StackSnapshot, get_stack_snapshot, read_commit_rows


if TYPE_CHECKING:
    from gerrit_workflow_tools.core.gerrit.changes import ChangeApi
    from gerrit_workflow_tools.core.gerrit.service import GerritService


# The changeish grammar lives in core.changeish; this module decides what a parsed changeish
# *means*. ChangeishKind is re-exported because Resolution.kind is part of the JSON contract; the
# resolution model (core.gerrit.resolution) is re-exported so callers keep one import.
__all__ = [
    "ChangeAmbiguousError",
    "ChangeResolutionError",
    "ChangeishKind",
    "LocalSibling",
    "Resolution",
    "SelectedChange",
    "SelectedReason",
    "format_local_sibling_note",
    "format_resolution_note",
    "resolve_changeish",
    "resolve_stack_changeish",
    "resolve_to_stack_sha",
]


def parse_changeish(s: str) -> Changeish:
    """Parse *s*, rejecting blank input: the grammar itself is total."""
    parsed = parse(s)
    if not parsed.raw:
        raise ChangeResolutionError("empty changeish")
    return parsed


def _prefix_as_rev(parsed: Changeish, local_stack: Callable[[], StackSnapshot]) -> Changeish:
    """A **Change-Id prefix** as a git rev: the stack commit whose Change-Id starts with it, else itself."""
    if parsed.kind != "change-id-prefix":
        return parsed
    try:
        matches = local_stack().carrying_prefix(parsed.raw)
    except (GitError, ConfigError, ChangeResolutionError):
        matches = []
    if len(matches) > 1:
        shorts = ", ".join(c.short_sha for c in matches)
        raise ChangeAmbiguousError(f"ambiguous Change-Id prefix {parsed.raw} in stack ({shorts})", alternatives=[])
    return replace(parsed, kind="git-rev", rev=matches[0].sha if matches else parsed.raw)


def local_commit_sha(cwd: Path | str | None, rev: str) -> str:
    """Full SHA of the commit *rev* names; the one "cannot resolve" error every command shares."""
    sha = commit_sha_or_none(cwd, rev)
    if sha is None:
        raise ChangeResolutionError(unresolved_rev_message(rev))
    return sha


def commit_or_change(cwd: Path | str | None, parsed: Changeish) -> tuple[Changeish, str | None]:
    """*parsed* and the commit it names; a git rev written like a change number (``2050``,
    ``c2050``) that names no commit becomes that change, with no commit (spec §2.2)."""
    if parsed.kind != "git-rev":
        return parsed, None
    change, rev = parsed.as_change(), parsed.rev or parsed.raw
    sha = local_commit_sha(cwd, rev) if change is None else commit_sha_or_none(cwd, rev)
    return (parsed, sha) if sha is not None or change is None else (change, None)


def resolve_changeish(  # noqa: PLR0913
    ref: str,
    *,
    client: GerritRest,
    cwd: Path | str | None,
    settings: Settings,
    branch: str | None = None,
    explicit_target: bool = False,
    changes: ChangeApi | None = None,
) -> Resolution:
    """Resolve *ref* to a :class:`Resolution` using stack context and Gerrit.

    With *changes* (a service's :class:`ChangeApi`) Gerrit is asked through the cache: what
    was just learned is not asked again, and what is learned here serves the next read.

    ``local_sha`` is the commit a git rev names, else the **local stack** commit carrying the
    selected change's Change-Id, however that change was addressed — provided that commit pushes
    to the selected change (same project and **push branch**). A commit carrying the Change-Id
    while pushing to another branch belongs to a **sibling**: it is ``local_sibling`` instead.
    Every command that reports a resolution takes it from here, so ``ger show`` and
    ``ger resolve`` cannot disagree on it.
    """
    resolution = _resolve_on_gerrit(
        ref,
        client=client,
        cwd=cwd,
        settings=settings,
        branch=branch,
        explicit_target=explicit_target,
        changes=changes,
    )
    selected = resolution.selected
    if resolution.local_sha is not None or selected is None:
        return resolution
    row = _local_stack_commit(cwd, selected.change_id, branch=branch, settings=settings)
    if row is None:
        return resolution
    sha = row.sha
    stack = _stack_context_or_none(cwd, branch, settings)
    if stack is None or (selected.project, selected.branch) == (stack.project, stack.push_branch):
        resolution.local_sha, resolution.local_row = sha, row
        return resolution
    on_push_branch = [alt for alt in resolution.alternatives if alt.branch == stack.push_branch]
    number = on_push_branch[0].number if len(on_push_branch) == 1 else None
    resolution.local_sibling = LocalSibling(sha=sha, branch=stack.push_branch, number=number)
    return resolution


def _stack_context_or_none(cwd: Path | str | None, branch: str | None, settings: Settings) -> StackContext | None:
    try:
        return resolve_stack_context(cwd, branch, settings=settings)
    except ChangeResolutionError:
        return None


def _local_stack_commit(
    cwd: Path | str | None, change_id: str, *, branch: str | None, settings: Settings
) -> Commit | None:
    """The **local stack** commit carrying *change_id*; ``None`` without one, or without a stack."""
    try:
        matches = get_stack_snapshot(cwd, branch, settings=settings).carrying(change_id)
    except (GitError, ConfigError):
        return None
    return matches[0] if matches else None


def _resolve_on_gerrit(  # noqa: PLR0913
    ref: str,
    *,
    client: GerritRest,
    cwd: Path | str | None,
    settings: Settings,
    branch: str | None,
    explicit_target: bool,
    changes: ChangeApi | None,
) -> Resolution:
    """:func:`resolve_changeish` before the local stack is searched for a Gerrit-side changeish."""
    parsed = parse_changeish(ref)
    resolution = Resolution(input=parsed.raw, kind=parsed.kind)
    parsed, sha = commit_or_change(
        cwd, _prefix_as_rev(parsed, lambda: get_stack_snapshot(cwd, branch, settings=settings))
    )

    # A git rev and a bare Change-Id both go through Change-Id narrowing; they differ only in
    # where the Change-Id comes from. Everything else addresses one change directly.
    change_id = parsed.change_id
    if sha is not None:
        resolution.local_sha = sha
        resolution.shadowed_change = parsed.as_change() is not None
        # The commit row, not just its message: `ger show` shows that very row (Resolution.local_row).
        resolution.local_row = read_commit_rows(cwd, "-1", resolution.local_sha)[0]
        change_id = extract_valid_change_id(resolution.local_row.body)
        if not change_id:
            return resolution

    if change_id is not None and parsed.kind in ("git-rev", "change-id"):
        try:
            if changes is not None:
                rows = changes.carrying(change_id)
            else:
                rows = client.query_changes(f"change:{change_id}", options=list(LIGHT_QUERY_OPTIONS))
        except GerritUnavailableError as unavailable:  # A local commit still shows; the overlay reports why.
            if parsed.kind != "git-rev":
                raise
            resolution.gerrit_unavailable = unavailable
            rows = []
        if not rows:
            return resolution
        try:
            stack = resolve_stack_context(cwd, branch, settings=settings)
        except ChangeResolutionError:
            if explicit_target and len(rows) == 1:
                return replace(resolution, selected=SelectedChange.from_change_row(rows[0]), selected_reason="unique")
            raise
        return narrow_matches(resolution, rows, push_branch=stack.push_branch, explicit_target=explicit_target)

    get_change = changes.get if changes is not None else client.get_change
    row = fetch_addressed_change(parsed, client, get_change, web_base=settings.gerrit_web_url or client.web_base)
    resolution.selected = SelectedChange.from_change_row(row)
    resolution.selected_reason = "unique"
    return resolution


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
    """

    def local_stack() -> StackSnapshot:
        return stack if stack is not None else get_stack_snapshot(cwd, branch, settings=settings)

    if stack is not None and (known := _full_sha_in(stack, ref)):
        return StackCommit(sha=known)  # the stack read names it already: nothing to ask git
    parsed, sha = commit_or_change(cwd, _prefix_as_rev(parse_changeish(ref), local_stack))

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
            parsed.raw, client=service.rest, cwd=cwd, settings=settings, branch=branch, explicit_target=True
        )
        if resolution.selected is None:
            raise ChangeResolutionError(unresolved_change_message(parsed.raw))
        change_id = resolution.selected.change_id

    # Searching the stack for the Change-Id already guarantees membership, so this path needs
    # no separate require_in_stack check.
    matches = local_stack().carrying(change_id)
    if not matches:
        raise ChangeResolutionError(not_in_stack_message(parsed.raw))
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


def _triplet_sibling_note(
    parsed: Changeish, sha: str, *, cwd: Path | str | None, branch: str | None, settings: Settings
) -> str | None:
    """The sibling note for a **triplet** naming another branch than the one *sha* pushes to. Offline."""
    if parsed.kind != "triplet" or parsed.branch is None:
        return None
    stack = _stack_context_or_none(cwd, branch, settings)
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
