"""Tests for upstream-based stack and :class:`~gerrit_workflow_tools.stack.Commit` parsing."""

from __future__ import annotations

from pathlib import Path

from gerrit_workflow_tools.core.stack.local_stack import (
    commits_in_range,
    merge_base_with_target,
    squash_cleaned,
)


def test_commits_in_range_are_commit_objects_with_change_ids(stack_repo: Path) -> None:
    _, _, tip = merge_base_with_target(stack_repo)
    rows = commits_in_range(stack_repo, f"{tip}..HEAD")
    assert len(rows) == 4
    assert all(c.change_id and c.change_id.startswith("I") for c in rows)
    assert rows[0].subject == "Refactor parser init"
    assert rows[-1].subject == "Cleanup after experiment"


def test_a_fold_underway_reads_as_the_message_it_becomes() -> None:
    body = (
        "# This is a combination of 2 commits.\n# This is the 1st commit message:\n\n"
        "Fix parser\n\nWhy it was wrong.\n\n"
        "# The commit message #2 will be skipped:\n\n# fixup! Fix parser"
    )
    assert squash_cleaned(body.splitlines()[0], body) == ("Fix parser", "Fix parser\n\nWhy it was wrong.")


def test_a_committed_message_that_starts_with_hash_lines_is_left_as_it_is() -> None:
    body = "# Header\n# Another header\n\nCommit description"
    assert squash_cleaned("# Header", body) == ("# Header", body)
