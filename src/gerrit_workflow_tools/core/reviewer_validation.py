"""Soft reviewer validation: how Gerrit's account search answers one reviewer name (CLI-agnostic).

The push prompt asks Gerrit (in the background, ADR-0006) and caches one
`ReviewerStatus` per `reviewer_key`; this module classifies the answer and turns the
cache into what the prompt shows. `fetch_reviewer_status` is the one query it makes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from gerrit_workflow_tools.core.reviewer_completion import (
    ReviewerLookup,
    account_query_exact_lookup,
    slug_from_suggest_or_account_row,
)


ReviewerStatus = Literal["ok", "unknown", "ambiguous"]


@dataclass(frozen=True)
class ReviewerValidationIssue:
    reviewer: str
    message: str


@dataclass(frozen=True)
class ReviewerValidation:
    issues: list[ReviewerValidationIssue]
    pending_checks: bool = False


def reviewer_key(reviewer: str) -> str:
    """The cache key of a typed reviewer name: stripped and lower-cased; empty means no reviewer."""
    return reviewer.strip().lower()


def reviewer_status_from_rows(reviewer: str, rows: Sequence[Mapping[str, Any]]) -> ReviewerStatus:
    """Classify an exact account query's *rows* for *reviewer*: one exact slug match is ok."""
    if not rows:
        return "unknown"
    low = reviewer_key(reviewer)
    exact = 0
    for row in rows:
        slug = slug_from_suggest_or_account_row(row)
        if slug and slug.lower() == low:
            exact += 1
    if exact > 1:
        return "ambiguous"
    if exact == 1:
        return "ok"
    if len(rows) > 1:
        return "ambiguous"
    return "ok"


def fetch_reviewer_status(client: ReviewerLookup, reviewer: str) -> ReviewerStatus:
    """Ask Gerrit's exact account search about *reviewer*; raises `GerritApiError` when the request fails."""
    return reviewer_status_from_rows(reviewer, client.query_accounts(account_query_exact_lookup(reviewer), n=8))


def validation_from_statuses(reviewers: Sequence[str], statuses: Mapping[str, ReviewerStatus]) -> ReviewerValidation:
    """Issues for the reviewers whose status is known; pending while any reviewer has none yet."""
    issues: list[ReviewerValidationIssue] = []
    pending = False
    for reviewer in reviewers:
        key = reviewer_key(reviewer)
        if not key:
            continue
        status = statuses.get(key)
        if status is None:
            pending = True
        elif status == "unknown":
            issues.append(
                ReviewerValidationIssue(reviewer=reviewer, message=f"Gerrit could not resolve reviewer `{reviewer}`.")
            )
        elif status == "ambiguous":
            issues.append(
                ReviewerValidationIssue(
                    reviewer=reviewer, message=f"Gerrit resolves reviewer `{reviewer}` ambiguously."
                )
            )
    return ReviewerValidation(issues=issues, pending_checks=pending)
