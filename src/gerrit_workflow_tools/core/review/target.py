"""What a review acts on: the review chain it walks (Gerrit's related changes of the reviewed
patchset), the changes a vote goes to, and the vote itself: planned, then sent.

Which patchset a review checks out is :mod:`~gerrit_workflow_tools.core.gerrit.patchset`'s;
:mod:`~gerrit_workflow_tools.core.review.checkout` only runs git. ``ger review --vote`` and
``ger serve``'s ``/vote`` both plan with :func:`plan_vote` and send with :func:`send_vote`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from gerrit_workflow_tools.core.comments.chain import CommentChain
from gerrit_workflow_tools.core.gerrit.change_view import ChangeView
from gerrit_workflow_tools.core.gerrit.comments import PUBLISH_GUARD_ENV, publish_blocked
from gerrit_workflow_tools.core.gerrit.patchset import GerritPatchset, resolve_change, resolve_patchset
from gerrit_workflow_tools.core.gerrit.rest import GerritApiError
from gerrit_workflow_tools.core.gerrit.service import GerritService
from gerrit_workflow_tools.core.gerrit.stack_context import ChangeResolutionError
from gerrit_workflow_tools.core.review.checkout import (
    ReviewState,
    ReviewUsageError,
    find_review,
    neighbour,
)
from gerrit_workflow_tools.core.review.votes import DEFAULT_LABEL, votes_ruled_out, your_votes
from gerrit_workflow_tools.core.stack.change_status import LogCommit
from gerrit_workflow_tools.core.usage import Refusal, UsageError


@dataclass(frozen=True)
class RelatedChange:
    """One change of a review chain as Gerrit's related changes list it, closed ones too."""

    number: int
    subject: str
    status: str
    """Gerrit's: ``NEW``, ``MERGED`` or ``ABANDONED``."""


def related_changes(related: Mapping[str, object]) -> list[RelatedChange]:
    """Every change of a RelatedChangesInfo, base first, merged and abandoned ones in their place."""
    rows = related.get("changes")
    members: list[RelatedChange] = []
    for row in reversed(rows if isinstance(rows, list) else []):
        number = row.get("_change_number") if isinstance(row, dict) else None
        if isinstance(number, int) and all(member.number != number for member in members):
            commit = row.get("commit")
            subject = commit.get("subject") if isinstance(commit, dict) else None
            status = str(row.get("status") or "NEW").upper()
            members.append(RelatedChange(number, subject if isinstance(subject, str) else "", status))
    return members


def chain_numbers(members: Sequence[RelatedChange], keep: int | None = None) -> list[int]:
    """The open changes of *members*, and *keep* (the change under review): closed meanwhile, it
    keeps its place, so the chain still goes on from it."""
    return [member.number for member in members if member.status == "NEW" or member.number == keep]


def related_chain(
    service: GerritService, key: str, patch_set: int | str = "current", keep: int | None = None
) -> tuple[list[int], list[RelatedChange]]:
    """The review chain *key* sits in at *patch_set*, base first, in one Gerrit request: its open
    change numbers with *keep* in its place even when closed (:func:`chain_numbers`), and every
    member, merged and abandoned ones too; ``([], [])`` when Gerrit cannot say."""
    try:
        members = related_changes(service.rest.get_related(key, patch_set))
    except GerritApiError:
        return [], []
    return chain_numbers(members, keep), members


def related_chain_numbers(
    service: GerritService, key: str, patch_set: int | str = "current", keep: int | None = None
) -> list[int]:
    """The open change numbers of :func:`related_chain`; ``[]`` when Gerrit cannot say."""
    return related_chain(service, key, patch_set, keep)[0]


def review_neighbour(
    service: GerritService, cwd: Path | str, state: ReviewState, step: int
) -> tuple[GerritPatchset, str | None, list[int]]:
    """The change *step* places up (``+1``) or down (``-1``) the review chain of *state*, at its
    current patchset, its URL, and the chain it was found in (base first): what ``ger review
    --next`` / ``--prev`` checks out, and the chain it moves along, so nobody asks Gerrit for it again.

    Raises :class:`~gerrit_workflow_tools.core.review.checkout.ReviewChainEndError` at the end of the chain.
    """
    # The change under review stays in the chain when it was abandoned or merged meanwhile: the walk goes on from it.
    chain = related_chain_numbers(service, state.key, state.patch_set, keep=state.number)
    target, url = resolve_patchset(service, cwd, f"change:{neighbour(chain, state.number, step)}", None)
    return target, url, chain


DraftsPublishedBy = Literal["push", "vote"]


def drafts_published_by(commit: LogCommit, *, is_local: bool, me: int | None) -> DraftsPublishedBy | None:
    """What publishes your drafts on *commit*'s change: ``push`` for your own commit of the local stack
    (``ger push`` publishes the drafts on the changes it sends), else ``vote`` (``ger review --vote``,
    ``ger reply --publish``). ``None`` when it is not on Gerrit: nothing there to publish.
    """
    if not commit.pushed:
        return None
    return "push" if is_local and me is not None and commit.owner_account_id == me else "vote"


@dataclass(frozen=True)
class VoteTarget:
    """One change a vote goes to: as Gerrit has it now, your drafts on it, the votes it rules out."""

    change: ChangeView
    drafts: tuple[CommentChain, ...]
    """The chains holding a draft of yours: what publishing sends with the vote."""
    ruled_out: tuple[str, ...]
    """Votes Gerrit does not let you give here (``votes_ruled_out``); empty: it takes them all."""
    own: bool = False
    """You own the change: a reviewer's vote on it is rare, publishing your drafts is not."""
    yours: Mapping[str, int] = field(default_factory=dict)
    """Your votes on its current patch set, by label: what a new patch set did not reset."""

    @property
    def number(self) -> int:
        """The change number."""
        return self.change.number or 0

    @property
    def draft_count(self) -> int:
        """How many drafts of yours a publish sends."""
        return sum(1 for chain in self.drafts for comment in chain.comments if comment.draft)


def changes_by_number(service: GerritService, numbers: Sequence[int]) -> list[ChangeView]:
    """The changes *numbers* name, in that order, as Gerrit has them now: one light query, details where they moved."""
    rows = service.changes.query(" OR ".join(f"change:{number}" for number in numbers), n=len(numbers))
    views = {view.number: view for view in map(ChangeView.from_payload, rows)}
    missing = [str(number) for number in numbers if number not in views]
    if missing:
        raise ChangeResolutionError(f"Gerrit has no change {', '.join(missing)}")
    return [views[number] for number in numbers]


def vote_targets(
    service: GerritService, changes: Sequence[ChangeView], votes: Mapping[str, int], *, me: int | None = None
) -> list[VoteTarget]:
    """*changes* with your drafts on each (one ``has:draft`` query, then chains only where it found
    some), the *votes* each rules out, and which are yours (*me*: your account id)."""
    numbers = [change.number for change in changes if change.number is not None]
    drafted = {view.number for view in service.comments.drafted_changes(numbers)}
    return [
        VoteTarget(
            change=change,
            drafts=tuple(service.comments.chains_with_drafts(change.key, change_updated=change.freshness))
            if change.number in drafted
            else (),
            ruled_out=tuple(votes_ruled_out(votes, change.permitted_votes)),
            own=change.owned_by(me),
            yours=your_votes(change, me),
        )
        for change in changes
    ]


def vote_changes(
    service: GerritService, cwd: Path, named: Sequence[str], *, chain: bool
) -> tuple[list[ChangeView], ReviewState | None]:
    """The changes to vote on, as Gerrit has them now, and the review whose patchset the vote must match.

    The changes *named* (changeishes), each read once; else the change under review here. With
    *chain*, every open change of the review chain of the one change named, or of the change under
    review.
    """
    if named:
        views = [resolve_change(service, cwd, changeish).view for changeish in named]
        if not chain:
            return views, None
        if len(views) != 1:
            raise UsageError("a chain vote names one change: the chain is the one it sits in")
        numbers = related_chain_numbers(service, views[0].key)
        return (changes_by_number(service, numbers) if len(numbers) > 1 else views), None
    state = find_review(cwd, service.settings)
    if state is None:
        raise ReviewUsageError("no review going on here: name the change with --change")
    numbers = (related_chain_numbers(service, state.key, state.patch_set) or [state.number]) if chain else []
    return changes_by_number(service, numbers or [state.number]), state


def review_moved(changes: Sequence[ChangeView], state: ReviewState | None) -> str | None:
    """Why the vote would miss what you read: Gerrit's patchset of the change under review is newer."""
    current = next((c.current_revision_number for c in changes if state and c.number == state.number), None)
    if state is None or current is None or current == state.patch_set:
        return None
    number = state.number
    return f"change {number} is at patchset {current}, you reviewed {state.patch_set}: run ger review {number} first"


class VoteMoved(Refusal):
    """The changes moved on since the vote was shown: nothing was sent; look again (``REFUSED``)."""


class VoteClosed(Refusal):
    """Every change to vote on is abandoned or merged: Gerrit takes no vote and no comment there (``REFUSED``)."""

    reason = "closed"
    """What ``ger serve`` serves beside the message: a client offers the way on instead of the vote."""


def _closed_words(targets: Sequence[VoteTarget]) -> str:
    """Which changes are closed, and what becomes of your drafts on them."""
    said = "; ".join(f"change {t.number} is {(t.change.status or 'closed').lower()}" for t in targets)
    drafts = sum(t.draft_count for t in targets)
    kept = {
        0: "",
        1: "; your draft on it stays a draft: publishable once the change is restored, or delete it",
    }.get(drafts, f"; your {drafts} drafts on it stay drafts: publishable once the change is restored, or delete them")
    return f"{said}: Gerrit takes no vote and no comment on it{kept}"


def moved_since_preview(changes: Sequence[ChangeView], previewed: Mapping[int, int]) -> str | None:
    """Why a vote must be looked at again: the changes are not those *previewed* (number: patchset), or one moved on."""
    shown = sorted(previewed)
    if shown != sorted(c.number for c in changes if c.number is not None):
        now = ", ".join(str(c.number) for c in changes)
        return f"the changes are {now} now, not {', '.join(map(str, shown))} as shown: look again"
    moved = [
        f"change {c.number} is at patchset {c.current_revision_number} now, not {previewed[c.number]}"
        for c in changes
        if c.number is not None and c.current_revision_number not in (None, previewed[c.number])
    ]
    return f"{'; '.join(moved)}: look again" if moved else None


@dataclass(frozen=True)
class VotePlan:
    """What a vote sends: per change your drafts and the votes, the message on each; nothing sent yet."""

    targets: tuple[VoteTarget, ...]
    votes: Mapping[str, int] = field(default_factory=dict)
    """Empty: your drafts (and the message) go out without a vote."""
    message: str | None = None
    keep_yours: bool = False
    """A chain vote: a change that carries your vote on a label keeps it (:meth:`keeps`); only a
    change you name gets a vote over yours."""

    def keeps(self, target: VoteTarget) -> dict[str, int]:
        """Your votes *target* keeps, by label: on a chain vote, those of the labels voted on."""
        return {label: target.yours[label] for label in self.votes if self.keep_yours and label in target.yours}

    def votes_on(self, target: VoteTarget) -> dict[str, int]:
        """The votes that go to *target*: all of them, but the labels where it keeps yours."""
        kept = self.keeps(target)
        return {label: value for label, value in self.votes.items() if label not in kept}

    @property
    def sends(self) -> list[VoteTarget]:
        """The changes something goes to: a vote, a draft, the message."""
        return [t for t in self.takes if self.votes_on(t) or t.draft_count or self.message]

    @property
    def takes(self) -> list[VoteTarget]:
        """The changes that take every vote: those it is sent to."""
        return [t for t in self.targets if not t.ruled_out]

    @property
    def skipped(self) -> list[VoteTarget]:
        """The changes that rule a vote out: nothing is sent to them."""
        return [t for t in self.targets if t.ruled_out]

    @property
    def draft_count(self) -> int:
        """How many drafts of yours go out, over every change it is sent to."""
        return sum(t.draft_count for t in self.takes)


@dataclass(frozen=True)
class VoteOption:
    """One vote to offer: what the project says it means, and which changes of a plan take it."""

    label: str
    value: int
    meaning: str
    """Gerrit's words for it ("Looks good to me, but someone else must approve"); empty when it did not say."""
    takes: tuple[int, ...]
    """The change numbers that let you give it: a chain vote skips the others."""
    keeps: tuple[int, ...] = ()
    """Of :attr:`takes`, the changes that keep your vote on the label (a chain vote): it does not go there."""


_DEFAULT_RANGE = (-2, -1, 0, 1, 2)


def vote_options(targets: Sequence[VoteTarget], *, keep_yours: bool = False) -> list[VoteOption]:
    """Every vote some change of *targets* lets you give: Code-Review first, each label's highest value first.
    With *keep_yours* (a chain vote), each says which changes keep your vote on its label.

    Where Gerrit did not say what you may give (no ``permitted_labels``), Code-Review -2 to +2 is
    offered, and taken by every such change: Gerrit itself then refuses what you may not.
    """
    labels: list[str] = []
    for target in targets:
        labels += [label for label in target.change.permitted_votes or {DEFAULT_LABEL: ()} if label not in labels]
    labels.sort(key=lambda label: (label != DEFAULT_LABEL, label))
    options: list[VoteOption] = []
    for label in labels:
        values: set[int] = set()
        for target in targets:
            permitted = target.change.permitted_votes
            values |= set(permitted.get(label, ())) if permitted else set(_DEFAULT_RANGE)
        for value in sorted(values, reverse=True):
            takes = tuple(t.number for t in targets if not votes_ruled_out({label: value}, t.change.permitted_votes))
            meanings = (t.change.label_meanings.get(label, {}).get(value) for t in targets)
            meaning = next((text for text in meanings if text), "")
            keeps = tuple(t.number for t in targets if keep_yours and t.number in takes and label in t.yours)
            options.append(VoteOption(label, value, meaning, takes, keeps))
    return options


def plan_vote(  # noqa: PLR0913
    service: GerritService,
    changes: Sequence[ChangeView],
    votes: Mapping[str, int],
    message: str | None = None,
    *,
    me: int | None = None,
    keep_yours: bool = False,
) -> VotePlan:
    """The plan of a vote with *votes* and *message* on *changes*; :class:`UsageError` when no change takes it,
    :class:`VoteClosed` when every one is abandoned or merged.

    *me* (your account id) tells which changes are yours and your votes on each. With
    *keep_yours* (a chain vote over several changes), a change that carries your vote on a label
    keeps it: the vote goes to the others, never silently over yours.
    """
    targets = tuple(vote_targets(service, changes, votes, me=me))
    if targets and all(not t.change.is_open for t in targets):
        raise VoteClosed(_closed_words(targets))
    # A chain of one change is that change, named: a vote there replaces yours.
    plan = VotePlan(targets, dict(votes), message or None, keep_yours=keep_yours and len(targets) > 1)
    if votes and not plan.takes:
        raise UsageError("; ".join(f"change {t.number} does not take {', '.join(t.ruled_out)}" for t in plan.skipped))
    return plan


def send_vote(
    service: GerritService, plan: VotePlan, *, sent: Callable[[VoteTarget], None] = lambda _target: None
) -> list[VoteTarget]:
    """Publish *plan*: on each change it sends to, your drafts, its votes there and the message; one REST call each.

    *sent* hears of each change once it went out. Refused (:class:`UsageError`) while
    :data:`PUBLISH_GUARD_ENV` is set, and when there is nothing to send.
    """
    if publish_blocked():
        raise UsageError(f"publishing is blocked: {PUBLISH_GUARD_ENV} is set in the environment")
    if not plan.sends:
        kept = "every change keeps your vote; " if plan.votes else ""
        raise UsageError(f"nothing to publish: {kept}no drafts of yours, no message")
    for target in plan.sends:
        service.comments.publish_drafts(target.change.key, message=plan.message, labels=plan.votes_on(target))
        sent(target)
    return plan.sends
