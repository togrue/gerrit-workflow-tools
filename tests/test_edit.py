"""Tests for ``ger edit``."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from gerrit_workflow_tools.cli.commands.edit import main as edit_main, main_reword as reword_main
from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main
from gerrit_workflow_tools.cli.common import ExitCode
from gerrit_workflow_tools.core.attention.cursor import AttentionCursors
from gerrit_workflow_tools.core.attention.edit_walk import resolve_edit_attention_commit
from gerrit_workflow_tools.core.config.settings import Settings
from gerrit_workflow_tools.core.git.run import git, git_out
from gerrit_workflow_tools.core.git.state import Worktree
from gerrit_workflow_tools.core.run_context import RunContext
from tests.change_store import ChangeStore
from tests.cli_gerrit_mocks import build_details_by_change_id, stack_rows_mb_to_head
from tests.conftest import run_cli
from tests.helpers import plain_git, write_rebase_head


def _cursors(repo: Path) -> AttentionCursors:
    return AttentionCursors.of(Worktree.from_cwd(repo))


def _configure_repo(repo: Path) -> None:
    git("config", "ger.webUrl", "https://g.example", cwd=repo)


def test_edit_help(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, out, _err = run_cli(stack_repo, edit_main, ["--help"], monkeypatch, catch_sys_exit=True)
    assert code == 0
    assert "[REV]" in out
    assert "reword" in out.lower()
    assert "--first-attention-commit" in out
    assert "--next" in out
    assert "--cursor" in out


def test_greword_help(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, out, _err = run_cli(stack_repo, reword_main, ["--help"], monkeypatch, catch_sys_exit=True)
    assert code == 0
    assert "ger reword" in out
    assert "--edit" in out
    assert "--drop" in out


def test_resolve_first_edit_attention_oldest_ci_failed(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"verified": -1}
    if len(overrides) > 1:
        overrides[-1] = {"unresolved_comment_count": 3}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    target, _notes = resolve_edit_attention_commit(
        RunContext.open(web_stack_repo, settings=Settings.from_cwd(web_stack_repo), gerrit=ChangeStore(details)),
        mode="first",
        branch=None,
    )
    assert target.sha == rows[0].sha


def test_resolve_first_edit_attention_none_when_green(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gerrit_workflow_tools.core.git.run import GitError

    _configure_repo(stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    details = build_details_by_change_id(rows)
    with pytest.raises(GitError, match="no commit needs edit attention"):
        resolve_edit_attention_commit(
            RunContext.open(stack_repo, settings=Settings.from_cwd(stack_repo), gerrit=ChangeStore(details)),
            mode="first",
            branch=None,
        )


def _fake_rebase_capture(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    captured: dict[str, str] = {}
    real_run = subprocess.run

    def fake_run(cmd, **kwargs):
        if plain_git(cmd)[:2] == ["git", "rebase"]:
            captured["short_sha"] = kwargs["env"]["GER_EDIT_SHORT_SHA"]
            return subprocess.CompletedProcess(cmd, 0)
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return captured


def test_edit_first_attention_commit_starts_rebase(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 2}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    captured = _fake_rebase_capture(monkeypatch)
    code, _out, err = run_cli(
        web_stack_repo, edit_main, ["--first-attention-commit"], monkeypatch, gerrit=ChangeStore(details)
    )
    assert code == 0, err
    assert captured["short_sha"] == rows[0].short_sha


def test_edit_bare_resume_starts_at_oldest(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 2}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    captured = _fake_rebase_capture(monkeypatch)
    code, _out, err = run_cli(web_stack_repo, edit_main, [], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    assert captured["short_sha"] == rows[0].short_sha
    from gerrit_workflow_tools.core.git.state import resolve_working_branch

    settings = Settings.from_cwd(web_stack_repo)
    branch = resolve_working_branch(web_stack_repo, settings=settings)
    assert branch is not None
    cursor = _cursors(web_stack_repo).get(branch)
    assert cursor is not None
    assert cursor.change_id == rows[0].change_id


def test_edit_cursor_flag_prints_status(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 1}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    _fake_rebase_capture(monkeypatch)
    run_cli(web_stack_repo, edit_main, ["--first-attention-commit"], monkeypatch, gerrit=ChangeStore(details))
    code, out, err = run_cli(web_stack_repo, edit_main, ["--cursor"], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    assert rows[0].change_id is not None
    assert rows[0].change_id in out
    assert "editAttention: True" in out


# -- Semantic exit codes, shared with `ger fix` --------------------------------------


@pytest.mark.parametrize(
    ("main_fn", "argv"),
    [
        (edit_main, []),
        (edit_main, ["--first-attention-commit"]),
        (reword_main, ["-n"]),
        (rebase_main, []),
    ],
)
def test_rebase_in_progress_is_refused_before_anything_moves(
    main_fn: Callable[..., int],
    argv: list[str],
    web_stack_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_rebase_head(web_stack_repo, "feature")
    rows = stack_rows_mb_to_head(web_stack_repo)
    store = ChangeStore(build_details_by_change_id(rows, per_index_overrides=[{"verified": -1} for _ in rows]))

    code, _out, err = run_cli(web_stack_repo, main_fn, argv, monkeypatch, gerrit=store)

    assert code == ExitCode.USAGE
    assert "finish it (`ger rebase --continue`) or `ger rebase --abort` first" in err
    assert _cursors(web_stack_repo).get("feature") is None


def test_cursor_stays_put_when_the_rebase_never_starts(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    store = ChangeStore(build_details_by_change_id(rows, per_index_overrides=[{"verified": -1} for _ in rows]))
    real_run = subprocess.run

    def failing_rebase(cmd, **kwargs):
        if plain_git(cmd)[:2] == ["git", "rebase"]:
            return subprocess.CompletedProcess(cmd, 128)
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", failing_rebase)
    code, _out, _err = run_cli(web_stack_repo, edit_main, ["-n"], monkeypatch, gerrit=store)

    assert code == 128
    assert _cursors(web_stack_repo).get("feature") is None


def test_greword_warns_when_the_change_id_changes(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    tip = rows[-1]
    store = ChangeStore(build_details_by_change_id(rows))
    argv = ["-m", "another change\n\nChange-Id: Iaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", tip.sha]
    code, _out, err = run_cli(web_stack_repo, reword_main, argv, monkeypatch, gerrit=store)

    assert code == 0
    assert f"warning: Change-Id {tip.change_id} left the stack" in err


def test_edit_cursor_needs_no_upstream_when_there_is_no_cursor(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("branch", "--unset-upstream", "feature", cwd=stack_repo, check=False)
    code, out, _err = run_cli(stack_repo, edit_main, ["--cursor"], monkeypatch)
    assert code == 0
    assert "attention cursor: (none)" in out


def test_attention_walk_end_has_its_own_exit_code(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = ChangeStore(build_details_by_change_id(stack_rows_mb_to_head(web_stack_repo)))
    code, _out, err = run_cli(web_stack_repo, edit_main, ["-n"], monkeypatch, gerrit=store)
    assert code == ExitCode.NO_EDIT_ATTENTION
    assert "no commit needs edit attention" in err


def test_set_cursor_twice_records_one_history_entry(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    store = ChangeStore(build_details_by_change_id(rows))

    run_cli(web_stack_repo, edit_main, ["--set-cursor", rows[0].sha], monkeypatch, gerrit=store)
    _code, out, _err = run_cli(web_stack_repo, edit_main, ["--set-cursor", rows[0].sha], monkeypatch, gerrit=store)

    assert "already at" in out
    _code, out, _err = run_cli(web_stack_repo, edit_main, ["--cursor-history"], monkeypatch, gerrit=store)
    assert len(out.splitlines()) == 1


def test_edit_says_where_it_stopped_and_what_comes_next(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stop names the commit, the ger way on, and at a commit with attention how to see why and answer."""
    _configure_repo(stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 1, "verified": -1, "cr": -1}
    store = ChangeStore(build_details_by_change_id(rows, per_index_overrides=overrides))

    code, _out, err = run_cli(stack_repo, edit_main, [rows[0].sha], monkeypatch, gerrit=store)

    assert code == 0, err
    assert err.splitlines()[-3:] == [
        f"stopped at {rows[0].short_sha} {rows[0].subject}",
        # Named by REV, not walked to: `ger edit -n` is not the way on here.
        "next: amend it (`git commit --amend`), then `ger rebase --continue` to finish",
        "once fixed, answer each comment `ger show` lists: `ger reply PATH:LINE --done` (or `-m TEXT`); "
        "`ger ci` shows what failed in the build; the reviewer says why in their comments or their message on Gerrit",
    ]


def test_edit_unknown_change_id_exits_not_found(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Used to exit 7 (GIT) because resolution errors were wrapped in GitError."""
    from gerrit_workflow_tools.cli.common import ExitCode

    code, _out, err = run_cli(stack_repo, edit_main, ["I" + "f" * 40], monkeypatch)
    assert code == ExitCode.NOT_FOUND
    assert "no commit in the local stack has that Change-Id" in err


def test_edit_ambiguous_change_id_exits_ambiguous(dup_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gerrit_workflow_tools.cli.common import ExitCode
    from tests.fixtures import _cid

    code, _out, err = run_cli(dup_repo, edit_main, [_cid("a")], monkeypatch)
    assert code == ExitCode.AMBIGUOUS
    assert "ambiguous" in err.lower()


def test_edit_rejects_a_commit_below_the_stack(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`ger edit` rewrites a stack commit, so the upstream tip is out of range."""
    from gerrit_workflow_tools.cli.common import ExitCode
    from gerrit_workflow_tools.core.git.run import git_out

    upstream_tip = git_out("rev-parse", "@{upstream}", cwd=stack_repo)
    code, _out, err = run_cli(stack_repo, edit_main, [upstream_tip], monkeypatch)
    assert code == ExitCode.NOT_FOUND
    assert "is not in the local stack" in err


def test_greword_shares_the_same_exit_codes(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gerrit_workflow_tools.cli.common import ExitCode

    code, _out, err = run_cli(stack_repo, reword_main, ["I" + "f" * 40], monkeypatch)
    assert code == ExitCode.NOT_FOUND
    assert "no commit in the local stack has that Change-Id" in err


@pytest.mark.parametrize(
    ("config", "shows"),
    [
        ({}, True),
        ({"ger.showAfterEdit": "false"}, False),
        ({"ger.showAfterEdit": "true"}, True),
    ],
)
@pytest.mark.parametrize("walk", [["-n"], ["--first-attention-commit"]])
def test_edit_walk_runs_show_unless_show_after_edit_is_off(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch, config: dict[str, str], shows: bool, walk: list[str]
) -> None:
    """Issue #33: on by default, for --next and --first-attention-commit."""
    rows = stack_rows_mb_to_head(web_stack_repo)
    assert len(rows) >= 2
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 2}
    overrides[1] = {"verified": -1}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    store = ChangeStore(details)
    calls: list[list[str]] = []

    def _run_show(argv: list[str] | None = None, *, gerrit: object | None = None) -> int:
        assert gerrit is store
        calls.append(list(argv or []))
        return 1

    monkeypatch.setattr("gerrit_workflow_tools.cli.main.run_show", _run_show)
    _fake_rebase_capture(monkeypatch)

    for key, value in config.items():
        git("config", key, value, cwd=web_stack_repo)
    code, _out, err = run_cli(web_stack_repo, edit_main, walk, monkeypatch, gerrit=store)
    assert code == 0, err
    assert calls == ([[rows[0].sha]] if shows else [])


def test_greword_next_ignores_show_after_edit(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git("config", "ger.showAfterEdit", "true", cwd=web_stack_repo)
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 2}
    details = build_details_by_change_id(rows, per_index_overrides=overrides)
    calls: list[list[str]] = []

    def _run_show(argv: list[str] | None = None, **_kwargs: object) -> int:
        calls.append(list(argv or []))
        return 0

    monkeypatch.setattr("gerrit_workflow_tools.cli.main.run_show", _run_show)
    monkeypatch.setenv("GIT_EDITOR", "true")  # an editor that runs without a terminal
    _fake_rebase_capture(monkeypatch)
    code, _out, err = run_cli(web_stack_repo, reword_main, ["-n"], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    assert calls == []


def test_edit_next_continues_a_stopped_rebase_then_stops_at_the_next_commit(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gerrit_workflow_tools.core.rewrite.rebase_state import rebase_in_progress

    _configure_repo(stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 1}
    overrides[1] = {"verified": -1}
    store = ChangeStore(build_details_by_change_id(rows, per_index_overrides=overrides))

    code, _out, err = run_cli(stack_repo, edit_main, ["--first-attention-commit"], monkeypatch, gerrit=store)
    assert code == 0, err
    assert rebase_in_progress(stack_repo)
    assert (
        "next: amend it (`git commit --amend`), then `ger rebase --continue` to finish; "
        "`ger edit -n` finishes and goes on to the next commit needing attention\n"
    ) in err

    code, _out, err = run_cli(stack_repo, edit_main, ["-n"], monkeypatch, gerrit=store)
    assert code == 0, err
    assert "continuing the rebase" in err
    assert "stopped at" in err
    assert rows[1].subject in err
    assert rebase_in_progress(stack_repo)
    cursor = _cursors(stack_repo).get("feature")
    assert cursor is not None
    assert cursor.change_id == rows[1].change_id


def test_edit_next_does_not_walk_when_continue_fails(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gerrit_workflow_tools.core.rewrite.rebase_state import rebase_in_progress

    _configure_repo(stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 1}
    overrides[1] = {"verified": -1}
    store = ChangeStore(build_details_by_change_id(rows, per_index_overrides=overrides))
    code, _out, err = run_cli(stack_repo, edit_main, [rows[0].sha], monkeypatch, gerrit=store)
    assert code == 0, err

    real_run = subprocess.run
    started: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        if plain_git(cmd)[:3] == ["git", "rebase", "--continue"]:
            return subprocess.CompletedProcess(cmd, 1)
        if plain_git(cmd)[:2] == ["git", "rebase"]:
            started.append(plain_git(cmd))
            return subprocess.CompletedProcess(cmd, 0)
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    code, _out, err = run_cli(stack_repo, edit_main, ["-n"], monkeypatch, gerrit=store)

    assert code == 1
    assert "continuing the rebase" in err
    assert "`ger edit -n` again" in err
    assert started == []
    assert rebase_in_progress(stack_repo)
    cursor = _cursors(stack_repo).get("feature")
    assert cursor is not None
    assert cursor.change_id == rows[0].change_id


def test_edit_next_stops_when_continue_leaves_the_rebase_running(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gerrit_workflow_tools.core.rewrite.rebase_state import rebase_in_progress

    _configure_repo(stack_repo)
    rows = stack_rows_mb_to_head(stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 1}
    store = ChangeStore(build_details_by_change_id(rows, per_index_overrides=overrides))
    code, _out, _err = run_cli(stack_repo, edit_main, [rows[0].sha], monkeypatch, gerrit=store)
    assert code == 0

    real_run = subprocess.run
    started: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        if plain_git(cmd)[:3] == ["git", "rebase", "--continue"]:
            return subprocess.CompletedProcess(cmd, 0)
        if plain_git(cmd)[:2] == ["git", "rebase"]:
            started.append(plain_git(cmd))
            return subprocess.CompletedProcess(cmd, 0)
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    code, _out, err = run_cli(stack_repo, edit_main, ["-n"], monkeypatch, gerrit=store)

    assert code == ExitCode.GIT
    assert "rebase is still in progress" in err
    assert started == []
    assert rebase_in_progress(stack_repo)


def test_the_walk_says_which_commit_it_chose_before_the_editor(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 2}
    store = ChangeStore(build_details_by_change_id(rows, per_index_overrides=overrides))
    monkeypatch.setenv("GIT_EDITOR", "true")  # an editor that runs without a terminal
    _fake_rebase_capture(monkeypatch)

    code, _out, err = run_cli(web_stack_repo, reword_main, ["--first-attention-commit"], monkeypatch, gerrit=store)

    assert code == 0, err
    assert f"rewording {rows[0].short_sha} {rows[0].subject} (oldest needing attention: 2 unresolved comments)" in err


def test_the_walk_ending_after_a_continued_rebase_is_no_error(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    overrides: list[dict] = [{}] * len(rows)
    overrides[0] = {"unresolved_comment_count": 1}
    store = ChangeStore(build_details_by_change_id(rows, per_index_overrides=overrides))
    code, _out, err = run_cli(web_stack_repo, edit_main, [rows[0].sha], monkeypatch, gerrit=store)
    assert code == 0, err

    code, _out, err = run_cli(web_stack_repo, edit_main, ["-n"], monkeypatch, gerrit=store)

    assert code == ExitCode.NO_EDIT_ATTENTION
    assert err.rstrip().endswith(
        "rebase finished: nothing changed, the local stack is as it was (4 commits)\n"
        "no commit needs edit attention (comments to answer, a failed build or a negative vote)"
    )
    assert "error:" not in err


def test_drop_says_what_it_dropped_and_how_to_get_it_back(
    web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    before = git_out("rev-parse", "HEAD", cwd=web_stack_repo)
    store = ChangeStore(build_details_by_change_id(rows))

    code, _out, err = run_cli(web_stack_repo, edit_main, ["--drop", rows[-1].sha], monkeypatch, gerrit=store)

    assert code == 0, err
    # Its change on Gerrit, from the overlay the target was found by: dropping it abandons nothing.
    assert re.search(
        rf"^dropped {rows[-1].short_sha} {re.escape(rows[-1].subject)}; its change \d+ stays open", err, re.M
    )
    assert "rebase finished: dropped 1 commit; the other 3 commits as they were\n" in err
    undo = err.split("to get it back: ")[1].splitlines()[0].split()
    git(*undo[1:], cwd=web_stack_repo)
    assert git_out("rev-parse", "HEAD", cwd=web_stack_repo) == before


def test_reword_warning_says_how_to_keep_the_old_change(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = stack_rows_mb_to_head(web_stack_repo)
    tip = rows[-1]
    argv = ["-m", "another change\n\nChange-Id: Iaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", tip.sha]
    store = ChangeStore(build_details_by_change_id(rows))
    code, _out, err = run_cli(web_stack_repo, reword_main, argv, monkeypatch, gerrit=store)

    assert code == 0
    assert "The old change stays open on Gerrit" in err
    assert f"put `Change-Id: {tip.change_id}` back with `ger reword" in err


def test_edit_takes_color_as_log_and_show_do(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--color never` is the shared flag (cli_args.add_color_args): accepted, not an unknown argument."""
    code, _out, err = run_cli(
        stack_repo, edit_main, ["--color", "never", "--cursor"], monkeypatch, gerrit=ChangeStore({})
    )
    assert code == 0 and "unrecognized arguments" not in err, err
