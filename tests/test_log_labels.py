"""``ger log``'s first column and hints: a **Change-Id prefix** per commit, and the one hint that matters most."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from gerrit_workflow_tools.cli.commands.log import main as log_main
from gerrit_workflow_tools.cli.commands.resolve import main as resolve_main
from gerrit_workflow_tools.cli.commands.show import main as gshow_main
from gerrit_workflow_tools.cli.common import ExitCode
from gerrit_workflow_tools.core.attention.reasons import Attention
from gerrit_workflow_tools.core.gerrit.change_resolution import resolve_stack_changeish
from gerrit_workflow_tools.core.gerrit.patchset import resolve_change
from gerrit_workflow_tools.core.git.run import git, git_out
from gerrit_workflow_tools.core.run_context import RunContext
from gerrit_workflow_tools.core.stack.change_status import LogCommit, PatchsetStatus
from gerrit_workflow_tools.core.stack.changeish import change_label, parse
from gerrit_workflow_tools.render.status_fmt import log_labels, primary_attention_hint
from tests.change_store import ChangeStore
from tests.cli_gerrit_mocks import build_details_by_change_id, stack_rows_mb_to_head
from tests.conftest import json_stdout, run_cli


def _commit(sha: str, change_id: str | None, *, reasons: tuple[str, ...] = (), number: int | None = None) -> LogCommit:
    return LogCommit(
        sha=sha,
        short_sha=sha[:7],
        summary="subj",
        change_id=change_id,
        pushed=True,
        abandoned=False,
        patchset_status=PatchsetStatus.ACTIVE,
        verified=1,
        code_review=2,
        comments_unresolved=2 if Attention.UNRESOLVED_COMMENTS in reasons else 0,
        attention_reasons=list(reasons),
        number=number,
    )


@pytest.mark.parametrize(
    ("value", "kind"),
    [("I1234", "change-id-prefix"), ("Iabcdef0", "change-id-prefix"), ("I123", "git-rev"), ("Ixyz1234", "git-rev")],
)
def test_a_change_id_prefix_is_its_own_kind(value: str, kind: str) -> None:
    assert parse(value).kind == kind


def test_a_change_on_gerrit_is_named_by_its_number_and_a_local_commit_by_its_sha() -> None:
    commits = [_commit("a" * 40, None, number=2050), _commit("b" * 40, None)]
    assert log_labels(commits) == {"a" * 40: "c2050  ", "b" * 40: "bbbbbbb"}


def test_a_shared_change_number_shows_the_shas() -> None:
    commits = [_commit("a" * 40, None, number=2050), _commit("b" * 40, None, number=2050)]
    assert log_labels(commits) == {"a" * 40: "aaaaaaa", "b" * 40: "bbbbbbb"}


@pytest.mark.parametrize(
    ("reasons", "key"),
    [
        ((Attention.WIP, Attention.DIVERGED), Attention.DIVERGED),
        ((Attention.WIP, Attention.NO_REVIEWERS, Attention.AHEAD_OF_GERRIT), Attention.WIP),
        ((Attention.UNRESOLVED_COMMENTS, Attention.CI_FAILED), Attention.CI_FAILED),
        ((Attention.UNRESOLVED_COMMENTS, Attention.CHAIN_BLOCKED), Attention.UNRESOLVED_COMMENTS),
    ],
)
def test_the_primary_hint_is_the_most_severe(reasons: tuple[str, ...], key: str) -> None:
    [(found, _text)] = primary_attention_hint(_commit("a" * 40, "I" + "1" * 40, reasons=reasons))
    assert found == key


def _log_labels(repo: Path, monkeypatch: pytest.MonkeyPatch, store: ChangeStore, *argv: str) -> list[str]:
    code, out, err = run_cli(repo, log_main, ["--color=never", *argv], monkeypatch, gerrit=store)
    assert code == 0, err
    return [m[1] for m in re.finditer(r"^(\S+)\s+[a-z~!?-] ", out, re.M)]


def test_every_log_label_resolves_to_its_commit_in_every_command(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What ``ger log`` prints in the first column, ``ger resolve``, ``ger show`` and the stack-rewriting
    commands (``resolve_stack_changeish``: fix, edit, reword, rebase) take back."""
    rows = stack_rows_mb_to_head(stack_repo)
    store = ChangeStore(build_details_by_change_id(rows))
    service = RunContext.open(stack_repo, gerrit=store).gerrit
    labels = _log_labels(stack_repo, monkeypatch, store)
    assert labels == [change_label(100 + i) for i in range(len(rows))]
    for label, row in zip(labels, rows, strict=True):
        for main_fn in (resolve_main, gshow_main):
            code, out, err = run_cli(stack_repo, main_fn, ["--json", label], monkeypatch, gerrit=store)
            assert code == 0, err
            assert json_stdout(out)["resolution"]["local_sha"] == row.sha
        assert resolve_stack_changeish(stack_repo, label, service=service, require_in_stack=True).sha == row.sha
        assert (
            f"c{resolve_change(service, stack_repo, label).view.number}" == label
        )  # ger checkout --update, ger review


def test_an_explicit_range_names_them_alike(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = ChangeStore(build_details_by_change_id(stack_rows_mb_to_head(stack_repo)))
    labels = _log_labels(stack_repo, monkeypatch, store)
    assert _log_labels(stack_repo, monkeypatch, store, "main..HEAD") == labels


def test_an_ambiguous_prefix_is_refused_and_a_longer_one_resolves(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for digit in "12":
        git("commit", "--allow-empty", "-m", f"more\n\nChange-Id: Iabcd{digit}{'0' * 35}", cwd=stack_repo)
    code, _out, err = run_cli(stack_repo, resolve_main, ["--json", "Iabcd"], monkeypatch, gerrit=ChangeStore({}))
    assert code != ExitCode.OK
    assert "ambiguous Change-Id prefix Iabcd in stack" in err
    code, out, err = run_cli(stack_repo, resolve_main, ["--json", "Iabcd1"], monkeypatch, gerrit=ChangeStore({}))
    assert code == 0, err
    assert json_stdout(out)["resolution"]["local_sha"] == git_out("rev-parse", "HEAD~1", cwd=stack_repo)


def test_a_prefix_no_stack_commit_carries_is_a_git_rev(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git("branch", "Ibeef1234", "HEAD~1", cwd=stack_repo)
    code, out, err = run_cli(stack_repo, resolve_main, ["--json", "Ibeef1234"], monkeypatch, gerrit=ChangeStore({}))
    assert code == 0, err
    assert json_stdout(out)["resolution"]["local_sha"] == git_out("rev-parse", "HEAD~1", cwd=stack_repo)
