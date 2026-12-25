"""Push options: what a push asks Gerrit for, how it rides on the ``refs/for`` refspec, and the
``git push`` runs of a push plan.

Reviewers (under the ``push`` strategy), topic, WIP, private and the drafts decision are sent
as Gerrit magic-ref options (``%r=…,wip,topic=…``). Does not print or prompt.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
from urllib.parse import quote

from gerrit_workflow_tools.core.reviewers.accounts import ReviewerStrategy


if TYPE_CHECKING:
    from gerrit_workflow_tools.core.push.plan import PushPlan
    from gerrit_workflow_tools.core.stack.local_stack import Commit


@dataclass(frozen=True)
class PushOptions:
    reviewers: tuple[str, ...]
    strategy: ReviewerStrategy
    topic: str | None = None
    wip: bool = False
    ready: bool = False
    """Mark the changes ready for review (``%ready``), the way back from :attr:`wip`."""
    private: bool = False
    remove_private: bool = False
    """Make the changes public again (``%remove-private``), the way back from :attr:`private`."""
    publish_comments: bool | None = None
    """Your drafts on the updated changes: ``True`` publish them, ``False`` keep them (overriding
    an account preference that publishes on push), ``None`` say nothing (there are none)."""
    chain_reviewers: bool = False
    """Give the changes the push creates the people who review the rest of their chain
    (:attr:`core.push.plan.PushPlan.chain_people`), over REST after the push."""


def refspec_option_segments(options: PushOptions) -> list[str]:
    """The magic-ref options *options* ride on the ``refs/for`` refspec with: ``r=…``, ``wip``, ``topic=…``…"""
    parts: list[str] = []
    if options.strategy == ReviewerStrategy.PUSH:
        parts.extend(f"r={name}" for name in options.reviewers)
    if options.wip:
        parts.append("wip")
    if options.ready:
        parts.append("ready")
    if options.private:
        parts.append("private")
    if options.remove_private:
        parts.append("remove-private")
    if options.topic:
        parts.append(f"topic={quote(options.topic, safe='')}")
    if options.publish_comments is not None:
        parts.append("publish-comments" if options.publish_comments else "no-publish-comments")
    return parts


def push_refspec(tip: str, push_branch: str, options: PushOptions) -> str:
    ref = f"{tip}:refs/for/{push_branch}"
    if parts := refspec_option_segments(options):
        ref += "%" + ",".join(parts)
    return ref


def push_argv(plan: PushPlan, tip: str | None = None, options: PushOptions | None = None) -> list[str]:
    """The ``git push`` of *plan*'s tip with its options; of *tip* or with *options* where given."""
    refspec = push_refspec(tip or plan.tip_sha, plan.push_branch, options or plan.options)
    return ["git", "push", plan.remote, refspec]


def wip_commits(plan: PushPlan) -> tuple[Commit, ...]:
    """The commits *plan* pushes as work-in-progress: from :attr:`PushPlan.wip_from` up, else all or none."""
    if plan.wip_from is None:
        return plan.commits if plan.options.wip else ()
    shas = [commit.sha for commit in plan.commits]
    return plan.commits[shas.index(plan.wip_from) :]


def push_argvs(plan: PushPlan) -> list[list[str]]:
    """The ``git push`` runs for *plan*: one, or two when only its top is WIP.

    Gerrit applies ``%wip`` to every change a push creates or updates, so a ready lower part
    goes first and the WIP top second (where the lower commits are already Gerrit's, unchanged).
    """
    wip = wip_commits(plan)
    if plan.wip_from is None or not wip:
        return [push_argv(plan)]
    as_wip = replace(plan.options, wip=True, ready=False)
    if len(wip) == len(plan.commits):
        return [push_argv(plan, options=as_wip)]
    ready_tip = plan.commits[len(plan.commits) - len(wip) - 1].sha
    return [
        push_argv(plan, ready_tip, replace(plan.options, wip=False)),
        push_argv(plan, options=as_wip),
    ]
