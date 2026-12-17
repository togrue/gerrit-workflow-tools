# Spec: docu/spec/commands/reply.md#publishing-with-ger-push

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from gerrit_workflow_tools.cli.commands.push import main as push_main
from gerrit_workflow_tools.cli.common import ExitCode
from gerrit_workflow_tools.cli.push._input_line import parse as parse_push_options_line
from gerrit_workflow_tools.core.git.run import git
from gerrit_workflow_tools.core.stack.local_stack import Commit, commits_in_range
from tests.change_store import ChangeStore
from tests.cli_gerrit_mocks import at_older_patchsets, build_details_by_change_id, web_edit
from tests.conftest import run_cli


class _Tty:
    def isatty(self) -> bool:
        return True


def _pushed(stack_repo: Path, *, updated: bool = True) -> tuple[ChangeStore, list[Commit], list[str]]:
    """The two commits below the ready boundary on Gerrit, with an older patchset unless *updated* is False."""
    rows = commits_in_range(stack_repo, "main..feature")[:2]
    details = build_details_by_change_id(rows)
    if updated:
        at_older_patchsets(details, stack_repo)
    return ChangeStore(details, accounts={7: {"_account_id": 7, "username": "alice"}}), rows, list(details)


def _with_draft(store: ChangeStore, key: str) -> None:
    store.set_drafts(key, {"f.py": [{"id": "d-1", "line": 1, "message": "Done", "unresolved": False, "patch_set": 1}]})


def _run_push(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], store: ChangeStore
) -> tuple[int, str, str, str | None]:
    mock_run = MagicMock(return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr=""))
    monkeypatch.setattr("gerrit_workflow_tools.core.push.plan.run_git_push", mock_run)
    code, out, err = run_cli(stack_repo, push_main, argv, monkeypatch, gerrit=store, catch_sys_exit=True)
    refspec = mock_run.call_args[0][0][-1] if mock_run.called else None
    return code, out, err, refspec


def _options(refspec: str | None) -> list[str]:
    assert refspec is not None
    return refspec.partition("%")[2].split(",") if "%" in refspec else []


def test_yes_with_publish_comments_publishes(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    code, _out, _err, refspec = _run_push(stack_repo, monkeypatch, ["-y", "--publish-comments"], store)
    assert code == ExitCode.OK
    assert "publish-comments" in _options(refspec)
    assert "no-publish-comments" not in _options(refspec)


def test_no_drafts_sends_no_comment_option(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, _rows, _keys = _pushed(stack_repo)
    _code, _out, _err, refspec = _run_push(stack_repo, monkeypatch, ["-y"], store)
    assert not any("publish-comments" in option for option in _options(refspec))


@pytest.mark.parametrize(("answer", "option"), [("", "publish-comments"), ("y", "publish-comments")])
def test_prompt_offers_to_publish_the_drafts(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch, answer: str, option: str
) -> None:
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    prompts: list[str] = []

    def _input(prompt: str = "") -> str:
        prompts.append(prompt)
        return answer

    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr("builtins.input", _input)
    code, out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert any("Push and publish 1 draft? [Y/n/p/r]" in p for p in prompts)
    assert "Drafts keep 1" in out
    assert option in _options(refspec)
    assert ("no-publish-comments" in _options(refspec)) is (option == "no-publish-comments")


def test_guard_blocks_publish_comments(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    monkeypatch.setenv("GER_NO_PUBLISH", "1")
    code, _out, err, refspec = _run_push(stack_repo, monkeypatch, ["-y", "--publish-comments"], store)
    assert code == ExitCode.USAGE
    assert "GER_NO_PUBLISH" in err
    assert refspec is None


def test_guard_never_offers_to_publish(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    monkeypatch.setenv("GER_NO_PUBLISH", "1")
    prompts: list[str] = []
    monkeypatch.setattr(sys, "stdin", _Tty())

    def _input(prompt: str = "") -> str:
        prompts.append(prompt)
        return ""

    monkeypatch.setattr("builtins.input", _input)
    code, _out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert not any("publish" in p for p in prompts)
    assert "no-publish-comments" in _options(refspec)


def _published(store: ChangeStore) -> list[str]:
    """The changes whose drafts were published over REST, in order."""
    return [str(call.args[0]) for call in store.calls_to("publish_drafts")]


def _answering(monkeypatch: pytest.MonkeyPatch, answer: str) -> list[str]:
    """A terminal on stdin that types *answer* at every question; the questions asked."""
    prompts: list[str] = []

    def _input(prompt: str = "") -> str:
        prompts.append(prompt)
        return answer

    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr("builtins.input", _input)
    return prompts


def test_drafts_on_commits_gerrit_already_has_are_published_over_rest(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing to push is no reason to refuse the drafts: they go up as a review, with no ``git push``."""
    store, rows, keys = _pushed(stack_repo, updated=False)
    _with_draft(store, keys[0])
    code, out, err, refspec = _run_push(stack_repo, monkeypatch, ["-y", "--publish-comments"], store)
    assert code == ExitCode.OK, err
    assert refspec is None
    assert _published(store) == [keys[0]]
    assert f"set {rows[0].short_sha}" in out and "publish-comments (1 draft)" in out
    assert "nothing to push" not in out


def test_yes_without_publish_comments_keeps_the_drafts_and_says_how(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, _rows, keys = _pushed(stack_repo, updated=False)
    _with_draft(store, keys[0])
    code, out, _err, refspec = _run_push(stack_repo, monkeypatch, ["-y"], store)
    assert code == ExitCode.OK
    assert refspec is None and _published(store) == []
    assert "nothing to push: Gerrit already has these commits" in out
    assert "1 draft kept: --publish-comments publishes them" in out


@pytest.mark.parametrize(("answer", "published"), [(None, True), ("", False), ("-publish-drafts", False)])
def test_with_nothing_to_push_the_options_line_offers_the_drafts(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch, answer: str | None, published: bool
) -> None:
    """The usual push options line, starting with publish-drafts: Enter publishes them over REST."""
    store, _rows, keys = _pushed(stack_repo, updated=False)
    _with_draft(store, keys[1])
    calls = _line_answers(monkeypatch, answer)
    code, out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert calls[0]["suffix"] == "publish-drafts"
    assert calls[0]["message"] == "Push options (Enter sets them on Gerrit, Up: history, Ctrl-C cancels): "
    assert "No new commits to push; 1 draft of yours" in out
    assert refspec is None
    assert _published(store) == ([keys[1]] if published else [])


def test_the_push_publishes_its_own_drafts_and_rest_those_below_it(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sent commit's drafts ride on ``publish-comments``; Gerrit does not publish where it gets no patchset."""
    rows = commits_in_range(stack_repo, "main..feature")[:2]
    details = build_details_by_change_id(rows)
    keys = list(details)
    at_older_patchsets({keys[1]: details[keys[1]]}, stack_repo)  # only the top one gets a new patchset
    store = ChangeStore(details)
    _with_draft(store, keys[0])
    _with_draft(store, keys[1])
    code, _out, err, refspec = _run_push(stack_repo, monkeypatch, ["-y", "--publish-comments"], store)
    assert code == ExitCode.OK, err
    assert "publish-comments" in _options(refspec)
    assert _published(store) == [keys[0]]


def test_guard_keeps_drafts_on_commits_gerrit_already_has(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, _rows, keys = _pushed(stack_repo, updated=False)
    _with_draft(store, keys[0])
    monkeypatch.setenv("GER_NO_PUBLISH", "1")
    prompts = _answering(monkeypatch, "")
    code, out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert prompts == [] and refspec is None and _published(store) == []
    assert "nothing to push: Gerrit already has these commits" in out


def test_publish_drafts_reaches_drafts_on_unchanged_commits_over_rest(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With publish-drafts asked for, a change Gerrit already has at that commit gets them as a review."""
    store, _rows, keys = _pushed(stack_repo, updated=False)
    _with_draft(store, keys[0])
    code, out, _err, _refspec = _run_push(stack_repo, monkeypatch, ["--dry-run", "--publish-comments"], store)
    assert code == ExitCode.OK
    assert "publish-comments (1 draft)" in out
    assert "stay drafts" not in out


def test_drafts_on_an_outdated_change_are_named(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An outdated change gets no patchset either, with --force pushing the commit above it: its drafts stay."""
    rows = commits_in_range(stack_repo, "main..feature")[:2]
    details = at_older_patchsets(build_details_by_change_id(rows), stack_repo)
    keys = list(details)
    web_edit(details[keys[0]], rows[0].sha)
    store = ChangeStore(details)
    _with_draft(store, keys[0])
    prompts: list[str] = []

    def _input(prompt: str = "") -> str:
        prompts.append(prompt)
        return ""

    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr("builtins.input", _input)
    code, out, _err, refspec = _run_push(stack_repo, monkeypatch, ["--force"], store)
    assert code == ExitCode.OK
    assert f"drafts on {rows[0].short_sha} stay drafts" in out
    assert "Drafts" not in out.replace(f"drafts on {rows[0].short_sha}", "")
    assert not any("publish" in p for p in prompts)
    assert "publish-comments" not in _options(refspec)


def _line_answers(monkeypatch: pytest.MonkeyPatch, answer: str | None) -> list[dict[str, object]]:
    """Make the confirmation the push options line; *answer* is what is typed, ``None`` takes the starting line."""
    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr("gerrit_workflow_tools.cli.push.confirm.options_line_available", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *_a: pytest.fail("drafts use the push options line too"))
    calls: list[dict[str, object]] = []

    def _prompt(*_a: object, **kw: object) -> object:
        calls.append(kw)
        return parse_push_options_line(str(kw["suffix"]) if answer is None else answer)

    monkeypatch.setattr("gerrit_workflow_tools.cli.push.confirm.prompt_branch_push_options", _prompt)
    return calls


def test_options_line_starts_with_publish_drafts(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Drafts get the usual push options line, with publish-drafts at its end: Enter publishes."""
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    calls = _line_answers(monkeypatch, None)
    code, out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert calls[0]["suffix"] == "publish-drafts"
    assert calls[0]["message"] == "Push options (Enter pushes, Up: history, Ctrl-C cancels): "
    assert "Drafts publish 1" in out
    assert "publish-comments" in _options(refspec)
    assert "no-publish-comments" not in _options(refspec)


@pytest.mark.parametrize("answer", ["", "alice", "publish-drafts -publish-drafts"])
def test_options_line_without_publish_drafts_keeps_them(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    _line_answers(monkeypatch, answer)
    code, _out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert "no-publish-comments" in _options(refspec)
    assert ("r=alice" in _options(refspec)) is (answer == "alice")


def test_options_line_with_other_options_and_publish_drafts(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    _line_answers(monkeypatch, "alice wip publish-drafts")
    code, _out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert {"r=alice", "wip", "publish-comments"} <= set(_options(refspec))


def test_config_off_starts_the_line_without_publish_drafts(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    git("config", "ger.pushPublishDrafts", "false", cwd=stack_repo)
    calls = _line_answers(monkeypatch, None)
    code, out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert calls[0]["suffix"] == ""
    assert "Drafts keep 1" in out
    assert "no-publish-comments" in _options(refspec)


def test_config_off_still_publishes_when_typed(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    git("config", "ger.pushPublishDrafts", "false", cwd=stack_repo)
    _line_answers(monkeypatch, "publish-drafts")
    code, _out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert "publish-comments" in _options(refspec)
    assert "no-publish-comments" not in _options(refspec)


def test_publish_comments_flag_starts_the_line_with_publish_drafts(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    git("config", "ger.pushPublishDrafts", "false", cwd=stack_repo)
    calls = _line_answers(monkeypatch, None)
    code, _out, _err, refspec = _run_push(stack_repo, monkeypatch, ["--publish-comments"], store)
    assert code == ExitCode.OK
    assert calls[0]["suffix"] == "publish-drafts"
    assert "publish-comments" in _options(refspec)


def test_no_drafts_no_publish_drafts_on_the_line(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, _rows, _keys = _pushed(stack_repo)
    calls = _line_answers(monkeypatch, None)
    code, _out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert calls[0]["suffix"] == ""
    assert not any("publish-comments" in option for option in _options(refspec))


def test_guard_starts_the_line_without_publish_drafts(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, _rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    monkeypatch.setenv("GER_NO_PUBLISH", "1")
    calls = _line_answers(monkeypatch, "publish-drafts")
    code, _out, _err, refspec = _run_push(stack_repo, monkeypatch, [], store)
    assert code == ExitCode.OK
    assert calls[0]["suffix"] == ""
    assert "no-publish-comments" in _options(refspec)


def _pushing_to(store: ChangeStore, keys: list[str], rows: list[Commit], monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """``git push`` that Gerrit takes: each change gets the local commit as patchset 2."""

    def _push(*_a: object, **_k: object) -> subprocess.CompletedProcess[str]:
        for key, row in zip(keys, rows, strict=True):
            store.upload_patchset(key, row.sha, 2)
        return subprocess.CompletedProcess(
            args=[], returncode=0, stdout="", stderr="remote: http://elsewhere/c/x/+/1\n"
        )

    mock_run = MagicMock(side_effect=_push)
    monkeypatch.setattr("gerrit_workflow_tools.core.push.plan.run_git_push", mock_run)
    return mock_run


@pytest.mark.parametrize(
    ("argv", "says"),
    [
        (["-y"], "1 draft stays a draft; publish with `ger reply --publish`, or push with --publish-comments"),
        (["-y", "--publish-comments"], "published 1 draft with the push"),
    ],
)
def test_yes_says_what_became_of_the_drafts_and_where_the_changes_are(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], says: str
) -> None:
    """Before: -y kept the drafts with no word about them, and only git's remote output followed."""
    store, rows, keys = _pushed(stack_repo)
    _with_draft(store, keys[0])
    _pushing_to(store, keys, rows, monkeypatch)
    code, out, _err = run_cli(stack_repo, push_main, argv, monkeypatch, gerrit=store)
    assert code == ExitCode.OK
    assert ("Drafts publish 1" if "--publish-comments" in argv else "Drafts keep 1") in out  # the status line
    closing = out.split("\nPushed to refs/for/main:\n")[1].splitlines()
    assert closing == [
        f"    {rows[0].short_sha}  # {rows[0].subject}  change 100, patchset 2  https://gerrit.example/c/testproj/+/100/2",
        f"    {rows[1].short_sha}  # {rows[1].subject}  change 101, patchset 2  https://gerrit.example/c/testproj/+/101/2",
        says,
    ]
