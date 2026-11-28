# Spec: docu/spec/change-and-commit-identifiers.md
# Covers: resolve_stack_changeish — the one path ger fix / edit / reword / rebase share

from __future__ import annotations

import pytest

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.gerrit.change_resolution import (
    ChangeAmbiguousError,
    ChangeResolutionError,
)
from gerrit_workflow_tools.core.gerrit.stack_resolution import resolve_stack_changeish
from gerrit_workflow_tools.core.git.run import git_out
from gerrit_workflow_tools.core.run_context import RunContext
from tests.fixtures import _cid


def _resolve(repo, ref, *, gerrit=None, **kwargs):
    service = RunContext.open(repo, settings=Settings.from_cwd(repo), gerrit=gerrit).gerrit
    return resolve_stack_changeish(repo, ref, service=service, **kwargs).sha


def test_resolve_unknown_change_id(stack_repo, monkeypatch):
    monkeypatch.chdir(stack_repo)
    with pytest.raises(ChangeResolutionError, match="no commit in the local stack has that Change-Id"):
        _resolve(stack_repo, "I" + "f" * 40)


def test_resolve_ambiguous_change_id(dup_repo, monkeypatch):
    monkeypatch.chdir(dup_repo)
    with pytest.raises(ChangeAmbiguousError, match="ambiguous Change-Id"):
        _resolve(dup_repo, _cid("a"))


# -- require_in_stack: the one axis on which the four commands differ ----------------


def test_require_in_stack_rejects_a_commit_below_the_stack(stack_repo, monkeypatch):
    """`ger fix` / `ger edit` / `ger reword` pass require_in_stack; a commit below the
    upstream tip cannot be rewritten by an interactive rebase over the stack.

    The upstream tip itself is the deterministic case: the stack is ``upstream_tip..HEAD``,
    which excludes it.
    """
    monkeypatch.chdir(stack_repo)
    upstream_tip = git_out("rev-parse", "@{upstream}", cwd=stack_repo)
    with pytest.raises(ChangeResolutionError, match="is not in the local stack"):
        _resolve(stack_repo, upstream_tip, require_in_stack=True)


def test_without_require_in_stack_any_commit_resolves(stack_repo, monkeypatch):
    """`ger rebase` takes the commit to rebase *from*, which normally sits below the stack."""
    monkeypatch.chdir(stack_repo)
    upstream_tip = git_out("rev-parse", "@{upstream}", cwd=stack_repo)
    assert _resolve(stack_repo, upstream_tip) == upstream_tip
