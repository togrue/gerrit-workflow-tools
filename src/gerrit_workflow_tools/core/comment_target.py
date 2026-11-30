"""Which change, commit and patchset a new comment is written on.

Spec: docu/spec/commands/comment.md § Where it goes.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gerrit_workflow_tools.core.comment_anchor import LocationError, blob_of, parse_location, repository_path
from gerrit_workflow_tools.core.config import Settings
from gerrit_workflow_tools.core.gerrit.change_view import ChangeView
from gerrit_workflow_tools.core.gerrit.rest import GerritUnavailableError
from gerrit_workflow_tools.core.gerrit.service import GerritService
from gerrit_workflow_tools.core.gerrit.stack_context import ChangeResolutionError, build_triplet, resolve_stack_context
from gerrit_workflow_tools.core.gerrit_show import resolve_show_commit_row
from gerrit_workflow_tools.core.git_run import commit_sha_or_none
from gerrit_workflow_tools.core.review_checkout import ReviewState
from gerrit_workflow_tools.core.stack import read_commit_rows


class MissingChangeIdError(ChangeResolutionError):
    """The commit a comment names has no valid Change-Id, so it has no triplet to key it by."""


@dataclass(frozen=True)
class CommentTarget:
    """The change a new comment belongs to, and the version of it the location refers to."""

    key: str
    """The change's triplet."""
    change_id: str
    commit: str | None
    """The local commit the location is checked against; ``None`` when Gerrit's is not fetched."""
    patch_set: int | None
    """The Gerrit patchset that *commit* is (or the current one, without a local commit).
    ``None`` when Gerrit has no patchset with these lines: not pushed, or rewritten locally."""
    change_url: str | None
    gerrit_unavailable: GerritUnavailableError | None = None
    """Why Gerrit could not be asked about *commit*: whether it has the lines is unknown then, so
    only a local comment can go on them, and only when asked for by name."""

    @property
    def on_gerrit(self) -> bool:
        """Whether a Gerrit draft can hold a comment on these lines."""
        return self.patch_set is not None


def resolve_comment_target(
    service: GerritService,
    cwd: Path | str,
    changeish: str | None,
    *,
    branch: str | None,
) -> CommentTarget:
    """The target for *changeish* (``HEAD`` when ``None``), in the full changeish grammar."""
    resolved = resolve_show_commit_row(
        cwd, changeish or "HEAD", service.rest, settings=service.settings, branch=branch, changes=service.changes
    )
    row = resolved.row
    change_id = row.valid_change_id
    if not change_id:
        raise MissingChangeIdError(f"commit {row.short_sha} has no Change-Id")
    selected = resolved.resolution.selected
    key = selected.triplet if selected is not None else service.cache_key(change_id)
    local = row.sha if resolved.is_local_commit else (commit_sha_or_none(cwd, row.sha) if row.sha else None)
    return target_for_commit(service, key, change_id, local, gerrit_current=not resolved.is_local_commit)


def local_target(cwd: Path | str, rev: str | None, *, settings: Settings, branch: str | None) -> CommentTarget:
    """Without Gerrit: the local commit *rev* (``HEAD`` when ``None``), keyed through the stack context."""
    sha = commit_sha_or_none(cwd, rev or "HEAD")
    if sha is None:
        raise ChangeResolutionError(f"no commit {rev or 'HEAD'!r} here (and Gerrit is not configured)")
    row = read_commit_rows(cwd, "-1", sha)[0]
    change_id = row.valid_change_id
    if not change_id:
        raise MissingChangeIdError(f"commit {row.short_sha} has no Change-Id")
    ctx = resolve_stack_context(cwd, branch, settings=settings)
    key = build_triplet(ctx.project, ctx.push_branch, change_id)
    return CommentTarget(key=key, change_id=change_id, commit=sha, patch_set=None, change_url=None)


def target_for_commit(
    service: GerritService,
    key: str,
    change_id: str,
    commit: str | None,
    *,
    gerrit_current: bool = False,
) -> CommentTarget:
    """The target for local *commit* of change *key*: which patchset it is on Gerrit, if any.

    *gerrit_current* says the commit was taken from Gerrit's current revision, so the
    change's current patchset applies even when the commit is not fetched locally. A Gerrit
    that cannot be asked leaves a local *commit* a target for a local comment
    (:attr:`CommentTarget.gerrit_unavailable`).
    """
    try:
        payload = service.changes.get_payloads([key]).get(key)
    except GerritUnavailableError as unavailable:
        if commit is None:
            raise  # Gerrit's commit, not here: nothing to anchor a local comment to either
        return CommentTarget(key, change_id, commit, patch_set=None, change_url=None, gerrit_unavailable=unavailable)
    view = ChangeView.from_payload(payload) if payload else None
    patch_set: int | None = None
    if view is not None:
        revision = view.revisions.get(commit.lower()) if commit else None
        if revision is not None:
            patch_set = revision.number
        elif gerrit_current:
            patch_set = view.current_revision_number
    return CommentTarget(
        key=key,
        change_id=change_id,
        commit=commit,
        patch_set=patch_set,
        change_url=view.url(service.web_base) if view is not None else None,
    )


def target_at_commit(service: GerritService, cwd: Path | str, target: CommentTarget, commit: str) -> CommentTarget:
    """*target*'s change at the version *commit*: the commit a viewer showed, whose lines the location counts in.

    A viewer can show another version of the change than the one its changeish names: an older
    patchset, or Gerrit's current one beside your rewritten commit. The comment belongs to the
    version shown. *commit* must be here, and be the target's own commit or a patchset Gerrit has.
    """
    sha = commit_sha_or_none(cwd, commit)
    if sha is None:
        raise ChangeResolutionError(f"no commit {commit[:12]} here to comment on")
    if sha == target.commit:
        return target
    at = target_for_commit(service, target.key, target.change_id, sha)
    if at.patch_set is None:
        raise ChangeResolutionError(f"commit {sha[:12]} is not a patchset of {target.key}")
    return at


def reviewed_elsewhere_target(
    service: GerritService, cwd: Path | str, location: str, review: ReviewState
) -> CommentTarget | None:
    """The change under review in another worktree, for a *location* only it has.

    ``ger review`` acts on the review worktree from anywhere; a comment written from your own
    checkout on a file its ``HEAD`` does not have, but the reviewed change does, is meant for that
    change. ``None`` when ``HEAD``'s commit has the file too (or neither has it): the comment stays
    on ``HEAD``, and a location that fits neither is reported there.
    """
    try:
        path = repository_path(cwd, parse_location(location)).path
    except LocationError:
        return None
    if blob_of(cwd, "HEAD", path) is not None or blob_of(cwd, review.commit, path) is None:
        return None
    change = review.change
    return target_for_commit(service, change.key, change.change_id, change.commit)
