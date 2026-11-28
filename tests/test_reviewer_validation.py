"""Soft reviewer validation in core: classifying Gerrit's exact account search answer."""

from __future__ import annotations

from typing import Any

from gerrit_workflow_tools.core.reviewers.completion import account_query_exact_lookup
from gerrit_workflow_tools.core.reviewers.validation import (
    fetch_reviewer_status,
    reviewer_status_from_rows,
    validation_from_statuses,
)


class _RecordingLookup:
    """A `ReviewerLookup` that answers every account query with *rows* and records what was asked."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.account_queries: list[tuple[str, int]] = []

    def query_accounts(self, query: str, *, n: int = 10) -> list[dict[str, Any]]:
        self.account_queries.append((query, n))
        return self.rows

    def suggest_change_reviewers(
        self, change_id: str, *, query: str | None = None, n: int = 20
    ) -> list[dict[str, Any]]:
        raise AssertionError("validation must not ask for suggestions")

    def get_plugin_project_reviewers(self, project: str) -> list[dict[str, Any]] | None:
        raise AssertionError("validation must not ask the reviewers plugin")


def test_status_from_rows_one_exact_slug_is_ok_even_among_others() -> None:
    assert reviewer_status_from_rows(" Ann ", [{"username": "ann"}, {"username": "anna"}]) == "ok"


def test_status_from_rows_no_rows_is_unknown() -> None:
    assert reviewer_status_from_rows("ann", []) == "unknown"


def test_status_from_rows_two_exact_slugs_are_ambiguous() -> None:
    assert reviewer_status_from_rows("ann", [{"username": "ann"}, {"username": "ANN"}]) == "ambiguous"


def test_status_from_rows_several_rows_without_exact_slug_are_ambiguous() -> None:
    assert reviewer_status_from_rows("an", [{"username": "ann"}, {"username": "anna"}]) == "ambiguous"


def test_status_from_rows_single_row_without_exact_slug_is_ok() -> None:
    assert reviewer_status_from_rows("an", [{"username": "anna"}]) == "ok"


def test_fetch_reviewer_status_sends_the_exact_lookup_query_for_eight_rows() -> None:
    client = _RecordingLookup([{"username": "ann"}])
    assert fetch_reviewer_status(client, " ann ") == "ok"
    assert client.account_queries == [(account_query_exact_lookup(" ann "), 8)]
    assert client.account_queries[0][0] == "username:ann"


def test_validation_lists_issues_only_for_reviewers_with_a_bad_status() -> None:
    v = validation_from_statuses(["Bad", " ", "new", "Twin"], {"bad": "unknown", "twin": "ambiguous"})
    assert [(i.reviewer, i.message) for i in v.issues] == [
        ("Bad", "Gerrit could not resolve reviewer `Bad`."),
        ("Twin", "Gerrit resolves reviewer `Twin` ambiguously."),
    ]
    assert validation_from_statuses([], {}).issues == []
