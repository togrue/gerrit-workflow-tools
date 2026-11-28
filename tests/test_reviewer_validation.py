"""Soft reviewer validation in core: classifying Gerrit's exact account search answer."""

from __future__ import annotations

from gerrit_workflow_tools.core.reviewers.validation import reviewer_status_from_rows, validation_from_statuses


def test_status_from_rows_one_exact_slug_is_ok_even_among_others() -> None:
    rows = [{"username": "ann"}, {"username": "anna"}]
    assert reviewer_status_from_rows(" Ann ", rows) == "ok"
    assert reviewer_status_from_rows("ann", []) == "unknown"
    assert reviewer_status_from_rows("ann", [{"username": "ann"}, {"username": "ANN"}]) == "ambiguous"
    assert reviewer_status_from_rows("an", rows) == "ambiguous"
    assert reviewer_status_from_rows("an", [{"username": "anna"}]) == "ok"


def test_validation_lists_issues_only_for_reviewers_with_a_bad_status() -> None:
    v = validation_from_statuses(["Bad", " ", "new", "Twin"], {"bad": "unknown", "twin": "ambiguous"})
    assert [(i.reviewer, i.message) for i in v.issues] == [
        ("Bad", "Gerrit could not resolve reviewer `Bad`."),
        ("Twin", "Gerrit resolves reviewer `Twin` ambiguously."),
    ]
    assert validation_from_statuses([], {}).issues == []
