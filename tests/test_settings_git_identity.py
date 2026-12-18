"""Settings-first git identity accessors (no subprocess on the happy path)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.git.run import git
from gerrit_workflow_tools.core.git.state import (
    checked_out_branch_name,
    configured_upstream_abbrev,
    resolve_upstream_abbrev_ref,
)
from tests.helpers import count_git


@pytest.mark.parametrize(
    ("remote", "merge", "abbrev"),
    [
        ("origin", "refs/heads/main", "origin/main"),
        ("origin", "refs/remotes/origin/main", None),  # a merge ref git itself would not write
        (".", "refs/heads/main", None),  # a local branch is no remote upstream
    ],
)
def test_configured_upstream_abbrev(remote: str, merge: str, abbrev: str | None) -> None:
    settings = Settings.from_map({"branch.feature.remote": remote, "branch.feature.merge": merge})
    assert configured_upstream_abbrev(settings, "feature") == abbrev


def test_resolve_upstream_abbrev_ref_settings_first(tmp_path: Path) -> None:
    settings = Settings.from_map(
        {
            "branch.feature.remote": "origin",
            "branch.feature.merge": "refs/heads/main",
        }
    )

    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("git should not run when branch upstream is in Settings")

    with patch("gerrit_workflow_tools.core.git.state.git", side_effect=boom):
        assert resolve_upstream_abbrev_ref(tmp_path, "feature", settings=settings) == "origin/main"


def test_the_checked_out_branch_is_read_anew_after_a_checkout(tmp_path: Path) -> None:
    """Nothing remembers the worktree across reads: after ``git checkout`` the next read sees the new branch."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git("init", "-b", "main", cwd=repo)
    (repo / "f").write_text("x\n", encoding="utf-8")
    git("add", "f", cwd=repo)
    git("commit", "-m", "init", cwd=repo)
    git("checkout", "-b", "feature", cwd=repo)

    with count_git() as run:
        assert checked_out_branch_name(repo) == "feature"
        git("checkout", "main", cwd=repo)
        assert checked_out_branch_name(repo) == "main"
    toplevel_parses = [
        c for c in run.call_args_list if c.args and c.args[0] == "rev-parse" and "--show-toplevel" in c.args
    ]
    assert len(toplevel_parses) == 2
