"""Tests for parsing Gerrit list-reviewers REST payloads."""

from __future__ import annotations

from gerrit_workflow_tools.core.reviewers.accounts import ReviewerAccount, reviewer_accounts_from_reviewer_list


def test_reviewer_accounts_from_flat_reviewer_list() -> None:
    rows = [
        {"_account_id": 1, "username": "alice", "email": "alice@example.com"},
        {"_account_id": 2, "username": "bob", "email": "bob@example.com"},
    ]
    out = reviewer_accounts_from_reviewer_list(rows)
    assert out == [
        ReviewerAccount(slug="alice", account_id=1),
        ReviewerAccount(slug="bob", account_id=2),
    ]


def test_reviewer_accounts_from_reviewer_info_list() -> None:
    rows = [
        {"state": "REVIEWER", "account": {"_account_id": 3, "username": "carol"}},
        {"state": "CC", "account": {"_account_id": 4, "name": "Dave"}},
    ]
    out = reviewer_accounts_from_reviewer_list(rows)
    assert len(out) == 2
    assert [(a.slug, a.cc) for a in out] == [("carol", False), ("Dave", True)]


def test_reviewer_accounts_skip_rows_that_name_nobody() -> None:
    rows = [
        "not-a-row",
        {"state": "REMOVED", "account": {"_account_id": 5, "username": "erin"}},
        {"_account_id": 6},
        {"state": "CC", "username": "frank"},
    ]
    assert reviewer_accounts_from_reviewer_list(rows) == [ReviewerAccount(slug="frank", cc=True)]  # type: ignore[arg-type]
