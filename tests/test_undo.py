"""``ger undo`` and ``ger oplog``: every rewrite ger makes is one step back, newest first."""

from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path

import pytest

from gerrit_workflow_tools.cli.commands.change_id import main as change_id_main
from gerrit_workflow_tools.cli.commands.edit import main as edit_main, main_reword
from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main
from gerrit_workflow_tools.cli.commands.undo import main as undo_main, main_oplog
from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.git.run import git, git_out
from gerrit_workflow_tools.core.rewrite import _operations
from gerrit_workflow_tools.core.rewrite.rebase_state import rebase_in_progress
from gerrit_workflow_tools.core.rewrite.reorder import StackStep, rewrite_stack
from tests.change_store import ChangeStore
from tests.cli_gerrit_mocks import build_details_by_change_id, stack_rows_mb_to_head
from tests.conftest import run_cli


def _gerrit(repo: Path) -> ChangeStore:
    return ChangeStore(build_details_by_change_id(stack_rows_mb_to_head(repo)))


def _head(repo: Path) -> str:
    return git_out("rev-parse", "HEAD", cwd=repo)


def _log(repo: Path, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    code, out, err = run_cli(repo, main_oplog, ["--json"], monkeypatch)
    assert code == 0, err
    operations: list[dict[str, object]] = json.loads(out)["operations"]
    return operations


def test_each_undo_goes_one_rewrite_further_back(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    heads = [_head(web_stack_repo)]
    rows = stack_rows_mb_to_head(web_stack_repo)
    rewrite_stack(
        web_stack_repo, [StackStep(c.sha) for c in reversed(rows)], settings=Settings.from_cwd(web_stack_repo)
    )
    heads.append(_head(web_stack_repo))
    for main, argv in ((main_reword, ["-m", "Better words", "HEAD~1"]), (edit_main, ["--drop", "HEAD~2"])):
        code, _out, err = run_cli(web_stack_repo, main, argv, monkeypatch, gerrit=_gerrit(web_stack_repo))
        assert code == 0, err
        heads.append(_head(web_stack_repo))

    logged = _log(web_stack_repo, monkeypatch)
    assert [op["what"] for op in logged] == [f'drop "{rows[2].subject}"', f'reword "{rows[1].subject}"', "reorder"]
    assert [op["undoable"] for op in logged] == [True, False, False]
    assert [(op["old_head"], op["new_head"]) for op in logged] == list(pairwise(heads))[::-1]

    for back in reversed(heads[:-1]):
        now = _head(web_stack_repo)
        code, _out, err = run_cli(web_stack_repo, undo_main, [], monkeypatch)
        assert code == 0, err
        assert _head(web_stack_repo) == back
        assert err.splitlines()[-1] == f"to redo it: git reset --keep {now[:9]}"
    code, _out, err = run_cli(web_stack_repo, undo_main, [], monkeypatch)
    assert code != 0 and "nothing more to undo" in err
    assert _head(web_stack_repo) == heads[0]


def test_a_rebase_that_stopped_is_one_operation(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = _head(web_stack_repo)
    assert run_cli(web_stack_repo, edit_main, ["HEAD~1"], monkeypatch, gerrit=_gerrit(web_stack_repo))[0] == 0
    assert rebase_in_progress(web_stack_repo)
    code, _out, err = run_cli(web_stack_repo, undo_main, [], monkeypatch)
    assert code != 0 and "a rebase is already in progress" in err
    (web_stack_repo / "amended.txt").write_text("x\n", encoding="utf-8")
    git("add", "amended.txt", cwd=web_stack_repo)
    git("commit", "-q", "--amend", "--no-edit", cwd=web_stack_repo)
    code, _out, err = run_cli(web_stack_repo, rebase_main, ["--continue"], monkeypatch, gerrit=_gerrit(web_stack_repo))
    assert code == 0, err
    [operation] = _log(web_stack_repo, monkeypatch)
    assert (operation["what"], operation["old_head"]) == ("rebase", before)
    assert run_cli(web_stack_repo, undo_main, [], monkeypatch)[0] == 0
    assert _head(web_stack_repo) == before and not (web_stack_repo / "amended.txt").exists()


def test_added_change_ids_can_be_undone(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git("commit", "-q", "--allow-empty", "-m", "No footer", cwd=web_stack_repo)
    before = _head(web_stack_repo)
    assert run_cli(web_stack_repo, change_id_main, ["--fix"], monkeypatch)[0] == 0
    assert _head(web_stack_repo) != before
    assert run_cli(web_stack_repo, undo_main, [], monkeypatch)[0] == 0
    assert _head(web_stack_repo) == before


def test_undo_keeps_what_came_after_and_what_is_not_committed(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, _out, err = run_cli(web_stack_repo, undo_main, [], monkeypatch)
    assert code != 0 and "nothing to undo: ger has not rewritten feature" in err

    assert (
        run_cli(
            web_stack_repo, main_reword, ["-m", "Better words", "HEAD"], monkeypatch, gerrit=_gerrit(web_stack_repo)
        )[0]
        == 0
    )
    reworded = _head(web_stack_repo)
    git("commit", "-q", "--allow-empty", "-m", "On top", cwd=web_stack_repo)
    code, _out, err = run_cli(web_stack_repo, undo_main, [], monkeypatch)
    assert code != 0 and "feature has moved since the last rewrite ger made" in err

    git("reset", "-q", "--hard", reworded, cwd=web_stack_repo)
    (web_stack_repo / "a.txt").write_text("mine\n", encoding="utf-8")
    assert run_cli(web_stack_repo, undo_main, [], monkeypatch)[0] == 0
    assert (web_stack_repo / "a.txt").read_text(encoding="utf-8") == "mine\n"


def test_the_log_is_per_branch_and_bounded_and_keeps_the_old_commits(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_operations, "KEPT", 2)
    old = _head(web_stack_repo)
    for text in ("one", "two", "three"):
        assert (
            run_cli(web_stack_repo, main_reword, ["-m", text, "HEAD"], monkeypatch, gerrit=_gerrit(web_stack_repo))[0]
            == 0
        )
    logged = _log(web_stack_repo, monkeypatch)
    assert [op["what"] for op in logged] == ['reword "two"', 'reword "one"']
    held = git_out("rev-list", "--glob=refs/ger/oplog", cwd=web_stack_repo).split()
    assert str(logged[1]["old_head"]) in held, "git gc keeps what an undo goes back to"
    assert old not in held, "and lets go of what is no longer logged"
    git("checkout", "-q", "-b", "other", cwd=web_stack_repo)
    assert _log(web_stack_repo, monkeypatch) == []
