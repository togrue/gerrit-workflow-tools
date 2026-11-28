"""Soft reviewer validation in core: classifying Gerrit's exact account search answer."""

from __future__ import annotations

from gerrit_workflow_tools.core.reviewer_validation import reviewer_status_from_rows, validation_from_statuses


def test_status_from_rows_one_exact_slug_is_ok_even_among_others() -> None:
    rows = [{"username": "ann"}, {"username": "anna"}]
    assert reviewer_status_from_rows(" Ann ", rows) == "ok"
    assert reviewer_status_from_rows("ann", []) == "unknown"
    assert reviewer_status_from_rows("ann", [{"username": "ann"}, {"username": "ANN"}]) == "ambiguous"
    assert reviewer_status_from_rows("an", rows) == "ambiguous"
    assert reviewer_status_from_rows("an", [{"username": "anna"}]) == "ok"


def test_validation_is_pending_until_every_named_reviewer_has_a_status() -> None:
    v = validation_from_statuses(["Bad", " ", "new"], {"bad": "unknown"})
    assert v.pending_checks is True
    assert [(i.reviewer, i.message) for i in v.issues] == [("Bad", "Gerrit could not resolve reviewer `Bad`.")]
    assert validation_from_statuses([], {}).pending_checks is False
