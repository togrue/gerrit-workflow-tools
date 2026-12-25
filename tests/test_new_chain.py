"""The stack rewritten in the object store is, commit for commit, what ``git rebase -i`` leaves behind."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.git.run import git, git_out
from gerrit_workflow_tools.core.git.version import git_version
from gerrit_workflow_tools.core.rewrite import reorder
from gerrit_workflow_tools.core.rewrite._replay_session import ANSWERS_LINE_BY_LINE
from gerrit_workflow_tools.core.rewrite.reorder import ReorderRefusal, StackRewrite, StackStep, rewrite_stack
from tests.cli_gerrit_mocks import stack_rows_mb_to_head


pytestmark = pytest.mark.skipif(
    (git_version(None) or (0, 0, 0)) < ANSWERS_LINE_BY_LINE, reason="this git leaves the rewrite to the rebase"
)

Plan = Callable[[list[str]], list[StackStep]]


def _picks(shas: list[str]) -> list[StackStep]:
    return [StackStep(sha) for sha in shas]


PLANS: dict[str, Plan] = {
    "swap the top two": lambda s: _picks([*s[:-2], s[-1], s[-2]]),
    "reverse": lambda s: _picks(s[::-1]),
    "drop the lowest": lambda s: [StackStep(s[0], "drop"), *_picks(s[1:])],
    "drop the top": lambda s: [*_picks(s[:-1]), StackStep(s[-1], "drop")],
    "fold": lambda s: [StackStep(s[0]), StackStep(s[-1], "fixup"), *_picks(s[1:-1])],
    "fold, taking the message": lambda s: [
        StackStep(s[0]),
        StackStep(s[-1], "fixup-take-message"),
        *_picks(s[1:-1]),
    ],
    "fold two, the message from the first": lambda s: [
        StackStep(s[1]),
        StackStep(s[3], "fixup-take-message"),
        StackStep(s[2], "fixup"),
        *_picks([s[0], *s[4:]]),
    ],
    "fold in place": lambda s: [*_picks(s[:2]), StackStep(s[2], "fixup"), *_picks(s[3:])],
}


@pytest.fixture
def odd_stack(stack_repo: Path) -> Path:
    """The stack with what a rewrite could lose: other authors, odd messages, an empty commit, a mode change."""
    author = {"GIT_AUTHOR_NAME": "Zoë O'Neil", "GIT_AUTHOR_EMAIL": "zoe@example.org"}
    dates = {"GIT_AUTHOR_DATE": "1500000000 -0330", "GIT_COMMITTER_DATE": "1500000001 +0000"}
    text = (
        "Odd\ton purpose  \nsecond line of the subject\n\n\n# no comment\n  indented\n\nChange-Id: I"
        + "6" * 40
        + "\n\n"
    )
    (stack_repo / "ünï code.txt").write_text("ü\n", encoding="utf-8")
    git("add", ".", cwd=stack_repo)
    git("update-index", "--chmod=+x", "ünï code.txt", cwd=stack_repo)
    git("commit", "-q", "--cleanup=verbatim", "-F", "-", cwd=stack_repo, env={**author, **dates}, input=text)
    git("commit", "-q", "--allow-empty", "-m", "Nothing in it\n\nChange-Id: I" + "7" * 40, cwd=stack_repo, env=dates)
    git("reset", "-q", "--hard", cwd=stack_repo)
    return stack_repo


def _described(repo: Path) -> str:
    """Every commit of the stack as the rewrite made it, but for its ids and the time it was made."""
    log = git_out("log", "-z", "--format=%T%n%an <%ae> %ad%n%cn <%ce>%n%B", "--date=raw", "main..HEAD", cwd=repo)
    return log + git_out("status", "--porcelain", cwd=repo)


def _rewrite(repo: Path, plan: Plan) -> StackRewrite:
    shas = [row.sha for row in stack_rows_mb_to_head(repo)]
    return rewrite_stack(repo, plan(shas), settings=Settings.from_cwd(repo))


def _no_rebase(*_args: object, **_kwargs: object) -> bool:
    raise AssertionError("a rebase was started")


@pytest.mark.parametrize("name", PLANS)
def test_the_new_chain_is_what_the_rebase_makes(odd_stack: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    before = git_out("rev-parse", "HEAD", cwd=odd_stack)
    with monkeypatch.context() as patched:
        patched.setattr(reorder, "_rebase", _no_rebase)
        done = _rewrite(odd_stack, PLANS[name])
    built = _described(odd_stack)
    assert done.previous_head == before and done.commits == stack_rows_mb_to_head(odd_stack)
    assert git_out("branch", "--show-current", cwd=odd_stack) == "feature"
    assert git_out("reflog", "-1", "--format=%gs", "feature", cwd=odd_stack).startswith("ger rewrite")

    git("reset", "-q", "--hard", before, cwd=odd_stack)
    monkeypatch.setattr(reorder, "build_new_chain", lambda *_args, **_kwargs: None)
    _rewrite(odd_stack, PLANS[name])
    assert built == _described(odd_stack)


def test_commits_below_the_change_keep_their_ids_and_files_that_stay_are_not_written(odd_stack: Path) -> None:
    rows = stack_rows_mb_to_head(odd_stack)
    written = (odd_stack / "a.txt").stat().st_mtime_ns
    done = _rewrite(odd_stack, PLANS["swap the top two"])
    assert [c.sha for c in done.commits[:-2]] == [c.sha for c in rows[:-2]]
    _rewrite(odd_stack, PLANS["reverse"])
    assert (odd_stack / "a.txt").stat().st_mtime_ns == written


@pytest.mark.parametrize("config", ["commit.gpgSign", "rebase.updateRefs"])
def test_what_only_a_rebase_does_is_left_to_the_rebase(odd_stack: Path, config: str) -> None:
    git("config", config, "true", cwd=odd_stack)
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(reorder, "_rebase", _no_rebase)
        with pytest.raises(AssertionError, match="a rebase was started"):
            _rewrite(odd_stack, PLANS["reverse"])


def test_an_untracked_file_in_the_way_is_refused_and_kept(stack_repo: Path) -> None:
    git("rm", "-q", "a.txt", cwd=stack_repo)
    git("commit", "-qm", "Remove a.txt\n\nChange-Id: I" + "5" * 40, cwd=stack_repo)
    (stack_repo / "a.txt").write_text("mine\n", encoding="utf-8")
    head = git_out("rev-parse", "HEAD", cwd=stack_repo)
    with pytest.raises(ReorderRefusal, match="the stack was left as it was"):
        _rewrite(stack_repo, PLANS["drop the top"])
    assert (stack_repo / "a.txt").read_text(encoding="utf-8") == "mine\n"
    assert git_out("rev-parse", "HEAD", cwd=stack_repo) == head
