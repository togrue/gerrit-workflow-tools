"""Mutations of git config keys owned by ger.

:class:`~gerrit_workflow_tools.core.config.Settings` is a read snapshot; these helpers
write. Any Settings taken before a write still reports the old value — take a fresh
snapshot if the new one has to be visible.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from gerrit_workflow_tools.core.config_keys import ConfigScope, legacy_key
from gerrit_workflow_tools.core.git_run import git


@dataclass(frozen=True)
class ConfigWrite:
    """A git config change to apply after the ``ger config`` editor closes."""

    key: str
    action: Literal["set", "unset"]
    value: str = ""
    scope: ConfigScope = ConfigScope.LOCAL


def set_branch_config(
    cwd: Path | str | None,
    branch: str,
    *,
    gerrit_reviewers: str | None = None,
) -> None:
    """Write branch-scoped Gerrit settings via ``git config``."""
    if gerrit_reviewers is not None:
        git("config", f"branch.{branch}.gerReviewers", gerrit_reviewers, cwd=cwd)


def apply_config_write(cwd: Path | str | None, write: ConfigWrite) -> None:
    """Apply one scoped set/unset (``ger config``, ``ger setup``).

    The key's pre-``ger.*`` name is removed at the same scope either way: a set moves it
    to the new name, and an unset must not let the old name answer in its place.
    """
    flag = None if write.scope is ConfigScope.SYSTEM else write.scope.flag
    if flag is None:
        raise ValueError(f"cannot write {write.key} at scope {write.scope.value}")
    old = legacy_key(write.key)
    if old is not None:
        git("config", flag, "--unset-all", old, cwd=cwd, check=False)
    if write.action == "unset":
        git("config", flag, "--unset-all", write.key, cwd=cwd, check=False)
        return
    git("config", flag, write.key, write.value, cwd=cwd)
