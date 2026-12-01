from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from gerrit_workflow_tools.core.git import run as git_run
from gerrit_workflow_tools.core.git.version import git_version, parse_git_version


@pytest.mark.parametrize(
    ("said", "version"),
    [
        ("git version 2.56.0\n", (2, 56, 0)),
        ("git version 2.49.1.windows.1\n", (2, 49, 1)),
        ("git version 2.45\n", (2, 45, 0)),
        ("not git\n", None),
    ],
)
def test_the_version_is_read_from_what_git_version_says(said: str, version: tuple[int, int, int] | None) -> None:
    assert parse_git_version(said) == version


def test_the_version_is_asked_once_per_git_executable(tmp_path: Path) -> None:
    """The first run asks ``git version``; the next ones read it from ger's cache."""
    with patch("gerrit_workflow_tools.core.git.run._run_git", wraps=git_run._run_git) as run:
        first = git_version(tmp_path)
        again = git_version(tmp_path)
    assert first is not None and first == again
    assert [c.args for c in run.call_args_list] == [("version",)]


def test_a_cache_written_for_another_git_is_not_believed(tmp_path: Path) -> None:
    from gerrit_workflow_tools.core.git import version as module

    git_version(tmp_path)
    module._cache_file().write_text('{"key": "elsewhere", "version": "git version 1.0.0"}', encoding="utf-8")
    assert git_version(tmp_path) != (1, 0, 0)
