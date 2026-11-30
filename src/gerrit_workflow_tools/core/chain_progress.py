"""**Chain progress**: where each change of a review chain stands on its way in, and how many of
a chain's changes stand where. What ``ger inbox`` draws as a chain's bar."""

from __future__ import annotations

from enum import Enum

from gerrit_workflow_tools.core.attention.reasons import Attention
from gerrit_workflow_tools.core.review_chain import ChainMember, ReviewChain


class MemberProgress(Enum):
    """Where one change of a review chain stands on its way in, best first: what a chain's
    progress is made of (:func:`chain_progress`)."""

    SUBMITTABLE = "submittable"
    APPROVED = "approved"
    """Code-Review +1 and nothing in the way, not submittable yet."""
    COMMENTS = "comments"
    """Unresolved comments, whoever's turn they are."""
    BLOCKED = "blocked"
    """Failed CI or a negative vote."""
    UNREVIEWED = "unreviewed"
    """No Code-Review vote yet, nothing else either."""


def member_progress(member: ChainMember) -> MemberProgress:
    """*member*'s :class:`MemberProgress`. Submittable wins over unresolved comments, which win over
    failed CI or a negative vote: the first says the change is through, the second what is left."""
    if member.submittable:
        return MemberProgress.SUBMITTABLE
    if member.comments_unresolved:
        return MemberProgress.COMMENTS
    if Attention.CI_FAILED in member.attention_reasons or Attention.REVIEW_ISSUES in member.attention_reasons:
        return MemberProgress.BLOCKED
    if (member.code_review or 0) >= 1:
        return MemberProgress.APPROVED
    return MemberProgress.UNREVIEWED


def chain_progress(chain: ReviewChain) -> dict[MemberProgress, int]:
    """How many members of *chain* stand at each :class:`MemberProgress`, best first (every one, zero or not)."""
    counts = dict.fromkeys(MemberProgress, 0)
    for member in chain.members:
        counts[member_progress(member)] += 1
    return counts
