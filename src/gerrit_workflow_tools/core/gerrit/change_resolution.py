"""Shared Gerrit changeish classification, stack context, and resolution."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from gerrit_workflow_tools.core.config.settings import ConfigError, Settings
from gerrit_workflow_tools.core.gerrit._direct_address import fetch_addressed_change
from gerrit_workflow_tools.core.gerrit._resolution import (
    ChangeAmbiguousError,
    LocalSibling,
    Resolution,
    SelectedChange,
    SelectedReason,
    format_local_sibling_note,
    format_resolution_note,
)
from gerrit_workflow_tools.core.gerrit.narrowing import narrow_matches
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
from gerrit_workflow_tools.core.git.run import GitError, commit_sha_or_none
from gerrit_workflow_tools.core.stack.change_id import extract_valid_change_id
from gerrit_workflow_tools.core.stack.changeish import (
    Changeish,
    ChangeishKind,
    parse,
    unresolved_rev_message,
)
from gerrit_workflow_tools.core.stack.local_stack import Commit, StackSnapshot, get_stack_snapshot, read_commit_rows


if TYPE_CHECKING:
    from gerrit_workflow_tools.core.gerrit.changes import ChangeApi


# The changeish grammar lives in core.stack.changeish; this module decides what a parsed changeish
# *means*. ChangeishKind is re-exported because Resolution.kind is part of the JSON contract; the
# resolution model (core.gerrit._resolution) is re-exported so callers keep one import.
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
]


def parse_changeish(s: str) -> Changeish:
    """Parse *s*, rejecting blank input: the grammar itself is total."""
    parsed = parse(s)
    if not parsed.raw:
        raise ChangeResolutionError("empty changeish")
    return parsed


def prefix_as_rev(parsed: Changeish, local_stack: Callable[[], StackSnapshot]) -> Changeish:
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
    stack = stack_context_or_none(cwd, branch, settings)
    if stack is None or (selected.project, selected.branch) == (stack.project, stack.push_branch):
        resolution.local_sha, resolution.local_row = sha, row
        return resolution
    on_push_branch = [alt for alt in resolution.alternatives if alt.branch == stack.push_branch]
    number = on_push_branch[0].number if len(on_push_branch) == 1 else None
    resolution.local_sibling = LocalSibling(sha=sha, branch=stack.push_branch, number=number)
    return resolution


def stack_context_or_none(cwd: Path | str | None, branch: str | None, settings: Settings) -> StackContext | None:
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
        cwd, prefix_as_rev(parsed, lambda: get_stack_snapshot(cwd, branch, settings=settings))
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
        except GerritUnavailableError:  # A local commit still shows; the overlay reports why.
            if parsed.kind != "git-rev":
                raise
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
