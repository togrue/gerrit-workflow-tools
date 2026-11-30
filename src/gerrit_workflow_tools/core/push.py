"""Push plan and push refusal. Prepare, revise, and execute. Does not print or prompt."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.gerrit.comments import publish_blocked
from gerrit_workflow_tools.core.gerrit.rest import GerritApiError
from gerrit_workflow_tools.core.gerrit.stack_context import ChangeResolutionError
from gerrit_workflow_tools.core.git.run import GitError, git
from gerrit_workflow_tools.core.git.state import (
    LAST_PUSH_PREFIX,
    effective_gerrit_destination_branch,
    refs_for_push_branch_name,
    resolve_upstream_parsed,
)
from gerrit_workflow_tools.core.push_checks import (
    PushBoundary,
    check_existing_changes,
    push_blocked,
    push_boundary,
    push_ready,
    side_commits_warning,
)
from gerrit_workflow_tools.core.push_options import PushOptions, push_argvs
from gerrit_workflow_tools.core.push_result import PushResult, gerrit_rejection, push_rejected_no_new_changes, result_of
from gerrit_workflow_tools.core.push_targets import NextPatchset, pushed_changes
from gerrit_workflow_tools.core.push_unchanged import (
    AbandonedChange,
    OutdatedChange,
    StateUpdate,
    UnchangedChange,
    apply_updates,
    planned_updates,
    unreached_options_warning,
)
from gerrit_workflow_tools.core.reviewers.accounts import ReviewerStrategy, resolve_push_reviewers
from gerrit_workflow_tools.core.reviewers.after_push import (
    PushMark,
    ReviewerApplyResult,
    add_chain_people,
    apply_reviewer_strategy_after_push_service,
    change_refs_for_commits,
    credential_error,
    needs_rest_assignment,
    push_marks,
    unknown_reviewers,
)
from gerrit_workflow_tools.core.rewrite.remote_tip import rebase_check
from gerrit_workflow_tools.core.run_context import RunContext
from gerrit_workflow_tools.core.stack.local_stack import Commit, commits_in_range
from gerrit_workflow_tools.core.usage import UsageError


@dataclass(frozen=True)
class PushPlan:
    branch: str
    push_branch: str
    remote: str
    tip_sha: str
    commits: tuple[Commit, ...]
    marks: dict[str, PushMark] | None
    boundary: PushBoundary
    options: PushOptions
    credential_error: str | None
    warnings: tuple[str, ...]
    update_last_pushed: bool
    unchanged: tuple[UnchangedChange, ...] = ()
    """Commits Gerrit already has as current patchsets: push options reach them over REST."""
    outdated: tuple[OutdatedChange, ...] = ()
    """Commits Gerrit already has as older patchsets: not sent, so Gerrit keeps its newer one."""
    abandoned: tuple[AbandonedChange, ...] = ()
    """Commits Gerrit has as patch sets of abandoned changes: not sent, and nothing is set on them."""
    next_patchsets: Mapping[str, NextPatchset] | None = None
    """What each sent commit becomes, by SHA (see :attr:`ExistingChanges.next_patchsets`)."""
    drafts: dict[str, int] = field(default_factory=dict)
    """Your unpublished drafts per pushed commit (short SHA -> count). On a commit Gerrit already has
    at that commit, they are published over REST, as Gerrit's ``publish-comments`` does on the rest."""
    wip_from: str | None = None
    """The first commit pushed as work-in-progress; those below it go up ready. ``None``: the options
    decide for every commit."""
    known_reviewers: frozenset[str] = frozenset()
    """Who already reviews one of the pushed changes: names Gerrit has an account for, known without asking."""
    chain_people: tuple[str, ...] = ()
    """The people who review the rest of the chain, proposed for the changes the push creates when it
    names no reviewers (:func:`chain_people`); :attr:`PushOptions.chain_reviewers` says whether they get them."""


@dataclass(frozen=True)
class PushRefusal:
    message: str
    boundary: PushBoundary | None = None
    warnings: tuple[str, ...] = ()


def run_git_push(cmd: list[str], cwd: Path | str | None) -> Any:
    return git(*cmd[1:], cwd=cwd, check=False)


def revise(plan: PushPlan, options: PushOptions, *, settings: Settings) -> PushPlan:
    """Take new push options; the drafts and chain reviewers decisions, ``--ready`` and ``--no-private``
    (the options line says none of them) are kept.

    A line asking for WIP drops ``--ready``, one asking for private drops ``--no-private``: each pair contradicts.
    """
    ready = plan.options.ready and not options.wip
    public = plan.options.remove_private and not options.private
    kept = plan.options
    options = replace(
        options,
        publish_comments=kept.publish_comments,
        chain_reviewers=kept.chain_reviewers,
        ready=ready,
        remove_private=public,
    )
    return replace(
        plan,
        options=options,
        credential_error=credential_error(options.strategy, options.reviewers, settings),
    )


def unknown_plan_reviewers(run: RunContext, plan: PushPlan) -> tuple[str, ...]:
    """The reviewers *plan* asks for that Gerrit has no account for (:func:`unknown_reviewers`)."""
    options = plan.options
    return unknown_reviewers(run.gerrit, options.strategy, options.reviewers, present=plan.known_reviewers)


def changes_nothing(plan: PushPlan) -> bool:
    """Nothing to send and nothing to set over REST: the push would leave Gerrit as it is."""
    reviewers = needs_rest_assignment(plan.options.strategy, plan.options.reviewers) and _reviewed_commits(plan)
    return not sent_commits(plan) and not state_updates(plan) and not reviewers


def sent_commits(plan: PushPlan) -> tuple[Commit, ...]:
    """The commits *plan* gives Gerrit as new patch sets: all but those already one of their change's patch sets."""
    known = {change.commit.sha for change in plan.unchanged} | {change.commit.sha for change in plan.outdated}
    known |= {change.commit.sha for change in plan.abandoned}
    return tuple(commit for commit in plan.commits if commit.sha not in known)


def created_commits(plan: PushPlan) -> tuple[Commit, ...]:
    """The commits *plan* makes new changes of; none while Gerrit was not asked (nobody knows)."""
    if plan.next_patchsets is None:
        return ()
    return tuple(commit for commit in sent_commits(plan) if commit.sha not in plan.next_patchsets)


def chain_reviewers_with(plan: PushPlan, on: bool) -> PushPlan:
    """*plan* giving the changes it creates the chain's people (:attr:`PushPlan.chain_people`), or not."""
    return replace(plan, options=replace(plan.options, chain_reviewers=on and bool(plan.chain_people)))


def _reviewed_commits(plan: PushPlan) -> tuple[Commit, ...]:
    """The commits reviewers reach over REST: all but the outdated ones, whose newer patchset Gerrit keeps."""
    outdated = {change.commit.sha for change in plan.outdated}
    return tuple(commit for commit in plan.commits if commit.sha not in outdated)


def state_updates(plan: PushPlan) -> tuple[StateUpdate, ...]:
    """What *plan* sets over REST on the changes Gerrit already has at that commit."""
    return planned_updates(plan.options, plan.unchanged, plan.drafts)


def publishable_drafts(plan: PushPlan) -> int:
    """Drafts this push would publish if asked: on every change but the outdated ones, while the guard allows it.

    Those it sends get Gerrit's ``publish-comments``; those Gerrit already has at that commit get a review.
    """
    if publish_blocked():
        return 0
    return sum(count for sha, count in plan.drafts.items() if sha not in kept_drafts_shas(plan))


def kept_drafts_shas(plan: PushPlan) -> set[str]:
    """Short SHAs whose drafts no push reaches: outdated (Gerrit keeps its newer patch set) or abandoned."""
    return {change.commit.short_sha for change in plan.outdated} | {
        change.commit.short_sha for change in plan.abandoned
    }


def publish_drafts_with(plan: PushPlan, publish: bool) -> PushPlan:
    """*plan* deciding to publish your drafts with the push, or to keep them. The guard always keeps."""
    if not plan.drafts:
        return plan
    return replace(plan, options=replace(plan.options, publish_comments=publish and not publish_blocked()))


def prepare_vanilla(
    cwd: Path,
    branch: str,
    *,
    settings: Settings,
    explicit_branch: bool,
    checked_out: str | None,
) -> list[str] | PushRefusal:
    parsed = resolve_upstream_parsed(cwd, branch, settings=settings)
    if explicit_branch and checked_out != branch:
        if not parsed:
            return PushRefusal(
                f"error: branch '{branch}' has no tracking upstream configured; cannot determine remote to push to"
            )
        remote_name, _rest = parsed
        return ["git", "push", remote_name, branch]
    return ["git", "push"]


def prepare(  # noqa: C901, PLR0912, PLR0913
    run: RunContext,
    branch: str,
    *,
    all_commits: bool = False,
    until: str | None = None,
    until_sha: str | None = None,
    first_parent: bool = True,
    reviewer_flags: Sequence[str] = (),
    strategy: str | None = None,
    topic: str | None = None,
    wip: bool = False,
    ready_for_review: bool = False,
    private: bool = False,
    remove_private: bool = False,
    no_rebase_check: bool = False,
    show_attributes: bool = False,
    update_last_pushed: bool = True,
    publish_comments: bool = False,
    force: bool = False,
    wip_from: str | None = None,
    chain_reviewers: bool = True,
) -> PushPlan | PushRefusal:
    cwd, settings = run.cwd, run.settings
    if topic and "," in topic:
        raise UsageError(f"invalid topic {topic!r}: a comma separates push options")
    if topic is not None and not topic.strip():
        raise UsageError("--topic needs a name: a push cannot clear a change's topic (do that in the web UI)")
    if blocked := push_blocked(run.worktree.repository_dir, branch):
        raise UsageError(blocked.message)
    destination = effective_gerrit_destination_branch(cwd, branch, settings=settings)
    if not destination:
        raise GitError("Internal error: Gerrit push mode without effective destination.")
    error, warnings = rebase_check(
        cwd,
        branch,
        policy=settings.push_remote_policy,
        no_rebase_check=no_rebase_check,
        settings=settings,
    )
    if error:
        return PushRefusal(error)

    reviewers = resolve_push_reviewers(cwd, branch, reviewer_flags, settings=settings)
    options = PushOptions(
        reviewers=tuple(reviewers),
        strategy=ReviewerStrategy(strategy or ReviewerStrategy.PUSH.value),
        topic=topic,
        wip=wip,
        ready=ready_for_review,
        private=private,
        remove_private=remove_private,
    )
    ready = push_ready(
        run,
        branch,
        all_commits=all_commits,
        until=until,
        until_sha=until_sha,
        first_parent=first_parent,
    )
    boundary = push_boundary(cwd, ready, head=branch)
    if all_commits and wip_from is None and not (wip or ready_for_review):
        # Past the ready boundary on purpose: what it held back goes up, but as work-in-progress.
        held = push_ready(run, branch, all_commits=False, until=until, until_sha=until_sha, first_parent=first_parent)
        wip_from = held.boundary_sha
    if not ready.push_tip_sha or not ready.push_range:
        return PushRefusal(
            "error: nothing to push (no commit below the ready boundary)", boundary=boundary, warnings=warnings
        )
    try:
        commits = commits_in_range(cwd, ready.push_range, first_parent=first_parent)
        existing = check_existing_changes(run, commits)
        ask_marks = show_attributes and not existing.gerrit_unavailable
        marks = push_marks(run, commits) if ask_marks else None
    except (ValueError, GerritApiError) as exc:
        return PushRefusal(f"error: {exc}", warnings=warnings)
    if wip_from is not None and wip_from not in {commit.sha for commit in commits}:
        if not all_commits:
            raise UsageError(
                f"--wip-from {wip_from[:8]} is not among the commits this push sends{boundary.beyond(until)}"
            )
        wip_from = None
    if first_parent and (side := side_commits_warning(cwd, ready.push_range, remote=settings.gerrit_remote)):
        warnings = (*warnings, side)
    if not force and (refusal := existing.refusal()):
        return PushRefusal(refusal, boundary=boundary, warnings=warnings)
    plan = PushPlan(
        branch=branch,
        push_branch=refs_for_push_branch_name(destination, settings=settings),
        remote=settings.gerrit_remote,
        tip_sha=ready.push_tip_sha,
        commits=tuple(commits),
        marks=marks,
        boundary=boundary,
        options=options,
        credential_error=credential_error(options.strategy, options.reviewers, settings),
        warnings=(*warnings, *existing.warnings),
        update_last_pushed=update_last_pushed,
        unchanged=existing.unchanged,
        outdated=existing.outdated,
        abandoned=existing.abandoned,
        next_patchsets=existing.next_patchsets,
        drafts=dict(existing.drafts),
        wip_from=wip_from,
        known_reviewers=existing.reviewers,
    )
    # A change created in a reviewed chain gets its people, unless the push names reviewers of its own.
    if not options.reviewers and created_commits(plan) and existing.people:
        plan = chain_reviewers_with(replace(plan, chain_people=existing.people), chain_reviewers)
    return publish_drafts_with(plan, publish_comments)


def execute(run: RunContext, plan: PushPlan | Sequence[str]) -> PushResult:
    cwd = run.cwd
    if not isinstance(plan, PushPlan):
        return result_of(run_git_push(list(plan), cwd))
    sent = bool(sent_commits(plan))  # else Gerrit says "no new changes": not run
    captured, rejected = PushResult(0), True
    for argv in push_argvs(plan) if sent else []:
        result = result_of(run_git_push(argv, cwd))
        if push_rejected_no_new_changes(result.stdout, result.stderr):
            continue  # this run had nothing new; another may have
        if result.returncode != 0:  # git's code passes through (spec/exit-codes.md)
            return replace(result, error_message=gerrit_rejection(result.stderr))
        captured, rejected = result, False
    if rejected:
        captured = PushResult(returncode=0, nothing_sent=True)
    _forget_pushed_changes(run, plan)
    pushed = () if rejected else pushed_changes(run, sent_commits(plan))
    reviewers, error = _apply_reviewers(run, plan)
    people = None
    if plan.options.chain_reviewers and not rejected and (created := created_commits(plan)):
        people = add_chain_people(run.gerrit, plan.chain_people, change_refs_for_commits(run, created))
    updates = state_updates(plan)
    failures = apply_updates(run.gerrit, updates) if updates else []
    failed_updates = {failure.update for failure in failures}
    unreached = unreached_options_warning(plan.options, plan.unchanged, plan.outdated, rejected=rejected)
    note = "\n".join(filter(None, (_update_last_pushed(cwd, plan), unreached)))
    failed = bool(error) or bool(failures) or any(r is not None and not r.ok for r in (reviewers, people))
    return replace(
        captured,
        returncode=int(failed),
        error_message=error,
        reviewers=reviewers,
        chain_reviewers=people,
        warning=note or None,
        updated=tuple(update for update in updates if update not in failed_updates),
        update_failures=tuple(failures),
        pushed=pushed,
    )


def _forget_pushed_changes(run: RunContext, plan: PushPlan) -> None:
    """Drop what the cache knows about the changes this push sent, "no such change" verdicts included.

    Only those: a commit Gerrit already had did not move, and what is set on it over REST
    drops it by itself. A failure here must not turn a successful push into a failed one.
    """
    with contextlib.suppress(ValueError, OSError, sqlite3.Error, ChangeResolutionError):
        refs = change_refs_for_commits(run, sent_commits(plan))
        run.gerrit.cache.invalidate_changes(refs)


def _apply_reviewers(run: RunContext, plan: PushPlan) -> tuple[ReviewerApplyResult | None, str | None]:
    commits = _reviewed_commits(plan)
    if not commits or not needs_rest_assignment(plan.options.strategy, plan.options.reviewers):
        return None, None
    result = apply_reviewer_strategy_after_push_service(
        run.gerrit,
        plan.options.strategy,
        list(plan.options.reviewers),
        change_refs_for_commits(run, commits),
    )
    return result, None


def _update_last_pushed(cwd: Path, plan: PushPlan) -> str | None:
    if not plan.update_last_pushed:
        return None
    marker = f"{LAST_PUSH_PREFIX}{plan.branch}"
    try:
        git("branch", "-f", marker, plan.tip_sha, cwd=cwd)
    except GitError as exc:
        return f"warning: could not update {marker}: {exc}"
    return None
