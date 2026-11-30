from __future__ import annotations

import sys
from pathlib import Path

import pytest

from gerrit_workflow_tools.cli.commands.fix import main as ger_fix_main
from gerrit_workflow_tools.cli.common import ExitCode
from gerrit_workflow_tools.core.git.run import git, git_out
from gerrit_workflow_tools.core.stack.change_id import extract_valid_change_id
from tests.change_store import ChangeStore
from tests.cli_gerrit_mocks import change_info_for_sha
from tests.conftest import run_cli
from tests.fixtures import _cid


def test_ger_fix_requires_staged_changes(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (stack_repo / "a.txt").write_text("unstaged only\n", encoding="utf-8")
    code, _out, err = run_cli(stack_repo, ger_fix_main, ["HEAD~1"], monkeypatch)
    assert code == 2
    assert "staged" in err.lower()


def test_ger_fix_prompt_stages_on_yes(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (stack_repo / "a.txt").write_text("prompt yes\n", encoding="utf-8")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "y")
    code, _out, err = run_cli(stack_repo, ger_fix_main, ["HEAD~1"], monkeypatch)
    assert code == 0, err
    subj = git_out("log", "-1", "--format=%s", cwd=stack_repo)
    assert subj.startswith("fixup! ")
    assert "No staged changes" in err


def test_ger_fix_prompt_declines_on_no(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (stack_repo / "a.txt").write_text("prompt no\n", encoding="utf-8")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "n")
    code, _out, err = run_cli(stack_repo, ger_fix_main, ["HEAD~1"], monkeypatch)
    assert code == 2
    assert "staged" in err.lower()
    # Declined: working tree still dirty, index still empty
    assert git("diff", "--quiet", cwd=stack_repo, check=False).returncode != 0
    assert git("diff", "--cached", "--quiet", cwd=stack_repo, check=False).returncode == 0


def test_ger_fix_prompt_diff_then_yes(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (stack_repo / "a.txt").write_text("see the diff\n", encoding="utf-8")
    answers = iter(["d", "y"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    code, _out, err = run_cli(stack_repo, ger_fix_main, ["HEAD~1"], monkeypatch)
    assert code == 0, err
    assert "see the diff" in err
    assert "diff --git" in err or "---" in err
    subj = git_out("log", "-1", "--format=%s", cwd=stack_repo)
    assert subj.startswith("fixup! ")


def test_ger_fix_refs_changes_local_ref(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``refs/changes/…`` form resolves via local ref (no fetch)."""
    tip = git_out("rev-parse", "HEAD~1", cwd=stack_repo)
    git("update-ref", "refs/changes/07/12345/2", tip, cwd=stack_repo)
    (stack_repo / "fixed.txt").write_text("touch it\n", encoding="utf-8")
    git("add", "fixed.txt", cwd=stack_repo)
    code, _out, err = run_cli(stack_repo, ger_fix_main, ["refs/changes/07/12345/2"], monkeypatch)
    assert code == 0, err
    subj = git_out("log", "-1", "--format=%s", cwd=stack_repo)
    assert subj.startswith("fixup! ")


def test_ger_fix_all_flag(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (stack_repo / "a.txt").write_text("all mode\n", encoding="utf-8")
    code, _out, err = run_cli(stack_repo, ger_fix_main, ["-a", "HEAD~1"], monkeypatch)
    assert code == 0, err
    subj = git_out("log", "-1", "--format=%s", cwd=stack_repo)
    assert subj.startswith("fixup! ")


def test_ger_fix_numeric_change_uses_gerrit_revision(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sha = git_out("rev-parse", "HEAD~1", cwd=web_stack_repo)
    # The change must carry the footer that is actually on that commit: a ChangeInfo whose
    # change_id disagrees with the commit it points at cannot occur in a real repository.
    cid = extract_valid_change_id(git_out("log", "-1", "--format=%B", sha, cwd=web_stack_repo))
    assert cid
    ch = change_info_for_sha(sha, cid, number=4242)
    ch["revisions"][sha]["ref"] = "refs/changes/42/4242/1"
    details = {str(ch["id"]): ch}
    (web_stack_repo / "b.txt").write_text("via gerrit\n", encoding="utf-8")
    git("add", "b.txt", cwd=web_stack_repo)
    code, _out, err = run_cli(web_stack_repo, ger_fix_main, ["change:4242"], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    subj = git_out("log", "-1", "--format=%s", cwd=web_stack_repo)
    assert subj.startswith("fixup! ")


def test_ger_fix_change_id_needs_no_gerrit_config(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A Change-Id is matched against the local stack, so ger.webUrl is irrelevant (ADR-0003).

    It used to be a CONFIG error: resolution went through Gerrit even though the answer was
    always a local commit."""
    cid = "Ibbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    code, _out, err = run_cli(stack_repo, ger_fix_main, [cid], monkeypatch)
    assert code == ExitCode.NOT_FOUND
    assert "no commit in the local stack has that Change-Id" in err
    assert "ger.webUrl" not in err


def test_ger_fix_change_not_on_stack_is_an_error(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Gerrit pointing at an object we do not have is a plain error now — no fetch (ADR-0003)."""
    missing = "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
    cid = "Icccccccccccccccccccccccccccccccccccccccc"
    ch = change_info_for_sha(missing, cid, number=7777)
    ch["revisions"][missing]["ref"] = "refs/changes/77/7777/3"
    details = {str(ch["id"]): ch}
    (web_stack_repo / "c.txt").write_text("no fetch path\n", encoding="utf-8")
    git("add", "c.txt", cwd=web_stack_repo)
    code, _out, err = run_cli(web_stack_repo, ger_fix_main, ["change:7777"], monkeypatch, gerrit=ChangeStore(details))
    assert code == ExitCode.NOT_FOUND
    assert "no commit in the local stack has that Change-Id" in err
    assert "fetch" not in err.lower()


def test_cli_ger_dispatches_fix(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gerrit_workflow_tools.cli.main import main as ger_main

    (stack_repo / "a.txt").write_text("via ger\n", encoding="utf-8")
    git("add", "a.txt", cwd=stack_repo)
    code, _out, err = run_cli(stack_repo, ger_main, ["fix", "HEAD~1"], monkeypatch)
    assert code == 0, err
    subj = git_out("log", "-1", "--format=%s", cwd=stack_repo)
    assert subj.startswith("fixup! ")


def test_ger_fix_bare_integer_names_a_commit_before_a_change(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A commit by that name wins over the change number (spec §2.2), and Gerrit is not asked."""

    def _gerrit_must_not_run(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Gerrit must not be consulted when the number names a commit")

    # The service builds its client on first use, so this trips on any attempt to ask Gerrit.
    monkeypatch.setattr("gerrit_workflow_tools.core.gerrit.service.HttpGerritRest", _gerrit_must_not_run)
    git("tag", "4242", "HEAD", cwd=stack_repo)
    (stack_repo / "a.txt").write_text("bare int\n", encoding="utf-8")
    git("add", "a.txt", cwd=stack_repo)
    code, _out, err = run_cli(stack_repo, ger_fix_main, ["4242"], monkeypatch)
    assert code == 0, err
    assert "note: '4242' is commit" in err and "for the Gerrit change write change:4242" in err


def test_ger_fix_json_includes_resolution_for_change_id(web_stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sha = git_out("rev-parse", "HEAD~1", cwd=web_stack_repo)
    cid = extract_valid_change_id(git_out("log", "-1", "--format=%B", sha, cwd=web_stack_repo))
    assert cid
    ch = change_info_for_sha(sha, cid, number=5151)
    details = {str(ch["id"]): ch}
    (web_stack_repo / "fixed.txt").write_text("json fix\n", encoding="utf-8")
    git("add", "fixed.txt", cwd=web_stack_repo)
    code, out, err = run_cli(web_stack_repo, ger_fix_main, ["--json", cid], monkeypatch, gerrit=ChangeStore(details))
    assert code == 0, err
    import json

    data = json.loads(out)
    assert data["fixup_sha"]
    # No `selected`: a Change-Id resolves against the local stack without asking Gerrit, so
    # there is no narrowing to report (ADR-0003).
    assert "resolution" not in data


def test_ger_fix_ambiguous_change_id_exits_4(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ambiguity is now a property of the stack, not of Gerrit (ADR-0003).

    `ger fix` never asks Gerrit which change a Change-Id names, so a Change-Id on several
    Gerrit branches is no longer ambiguous here. Two *stack commits* sharing one still are.
    """
    cid = _cid("2")
    (stack_repo / "dup.txt").write_text("duplicate change-id\n", encoding="utf-8")
    git("add", "dup.txt", cwd=stack_repo)
    git("commit", "-m", f"Duplicate footer\n\nChange-Id: {cid}", cwd=stack_repo)

    (stack_repo / "e.txt").write_text("ambig\n", encoding="utf-8")
    git("add", "e.txt", cwd=stack_repo)
    code, _out, err = run_cli(stack_repo, ger_fix_main, [cid], monkeypatch)
    assert code == ExitCode.AMBIGUOUS
    assert "ambiguous" in err.lower()


def test_fix_of_a_fixup_targets_the_original_commit(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = git_out("log", "-1", "--format=%s", "HEAD~1", cwd=stack_repo)
    for content in ("one", "two"):
        (stack_repo / "fixup.txt").write_text(content, encoding="utf-8")
        git("add", "fixup.txt", cwd=stack_repo)
        target = "HEAD" if content == "two" else "HEAD~1"
        code, _out, err = run_cli(stack_repo, ger_fix_main, [target], monkeypatch)
        assert code == 0, err

    assert git_out("log", "-1", "--format=%s", cwd=stack_repo) == f"fixup! {original}"


def test_fix_prints_the_new_commit(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (stack_repo / "fixup.txt").write_text("x", encoding="utf-8")
    git("add", "fixup.txt", cwd=stack_repo)
    code, out, _err = run_cli(stack_repo, ger_fix_main, ["HEAD~1"], monkeypatch)
    assert code == 0
    assert out.strip() == git_out("log", "-1", "--format=%h %s", cwd=stack_repo)


def test_fix_hint_folds_the_fixup_and_ger_edit_never_folds_it_behind_your_back(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``ger fix`` names ``ger rebase --autosquash``; ``ger edit`` keeps fixups even with rebase.autosquash."""
    from gerrit_workflow_tools.cli.commands.edit import main as edit_main
    from gerrit_workflow_tools.cli.commands.rebase import main as rebase_main

    git("config", "ger.webUrl", "https://g.example", cwd=stack_repo)
    git("config", "rebase.autosquash", "true", cwd=stack_repo)
    monkeypatch.setenv("GIT_EDITOR", "true")
    target = git_out("log", "-1", "--format=%s", "HEAD~2", cwd=stack_repo)
    (stack_repo / "fixup.txt").write_text("x", encoding="utf-8")
    git("add", "fixup.txt", cwd=stack_repo)
    code, _out, err = run_cli(stack_repo, ger_fix_main, ["HEAD~2"], monkeypatch)
    assert code == 0, err
    assert err.strip().endswith("next: squash it with `ger rebase --autosquash`")
    count = len(git_out("rev-list", "@{u}..HEAD", cwd=stack_repo).split())

    code, _out, err = run_cli(stack_repo, edit_main, ["--drop", "HEAD~1"], monkeypatch, gerrit=ChangeStore({}))
    assert code == 0, err
    assert git_out("log", "-1", "--format=%s", cwd=stack_repo) == f"fixup! {target}"
    assert len(git_out("rev-list", "@{u}..HEAD", cwd=stack_repo).split()) == count - 1

    code, _out, err = run_cli(stack_repo, rebase_main, ["--no-autosquash"], monkeypatch, gerrit=ChangeStore({}))
    assert code == 0, err
    assert git_out("log", "-1", "--format=%s", cwd=stack_repo) == f"fixup! {target}", "kept despite rebase.autosquash"

    code, _out, err = run_cli(stack_repo, rebase_main, ["--autosquash"], monkeypatch, gerrit=ChangeStore({}))
    assert code == 0, err
    subjects = git_out("log", "--format=%s", "@{u}..HEAD", cwd=stack_repo).splitlines()
    assert target in subjects and not any(s.startswith("fixup!") for s in subjects)


def test_fix_during_a_rebase_says_to_finish_it_the_ger_way(stack_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """At an edit stop: finish with ``ger rebase --continue`` (it refuses unstaged changes), then squash."""
    git("config", "ger.webUrl", "https://g.example", cwd=stack_repo)
    git("rebase", "-q", "-i", "HEAD~2", cwd=stack_repo, env={"GIT_SEQUENCE_EDITOR": "sed -i -e 2s/^pick/edit/"})
    (stack_repo / "fixup.txt").write_text("x", encoding="utf-8")
    git("add", "fixup.txt", cwd=stack_repo)

    code, _out, err = run_cli(stack_repo, ger_fix_main, ["HEAD~1"], monkeypatch)

    assert code == 0, err
    assert err.strip().endswith(
        "next: finish the rebase (`ger rebase --continue`), then squash it with `ger rebase --autosquash`"
    )


# --- Whether the fixup folds cleanly ---------------------------------------------


_NOTES = "one\ntwo\nthree\nfour\nfive\nsix\n"


@pytest.fixture(params=["in-one-process", "pick-by-pick"])
def replay(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Each fold check both ways: one ``merge-tree --stdin`` (git 2.49+), and a git that answers only at its end."""
    from gerrit_workflow_tools.core.rewrite import preview as reorder_preview

    if request.param == "pick-by-pick":
        monkeypatch.setattr(reorder_preview, "answers_line_by_line", lambda _cwd: False)
    return str(request.param)


def _notes_chain(repo: Path) -> tuple[str, str]:
    """Two commits on the stack: one adds notes.txt, the next changes its fifth line. Their short ids."""
    (repo / "notes.txt").write_text(_NOTES, encoding="utf-8")
    git("add", "notes.txt", cwd=repo)
    git("commit", "-q", "-m", "notes: add", cwd=repo)
    adds = git_out("rev-parse", "--short=7", "HEAD", cwd=repo)
    (repo / "notes.txt").write_text(_NOTES.replace("five", "FIVE"), encoding="utf-8")
    git("commit", "-q", "-am", "notes: shout two", cwd=repo)
    return adds, git_out("rev-parse", "--short=7", "HEAD", cwd=repo)


def test_a_fixup_that_would_conflict_is_refused_and_says_what_is_in_the_way(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch, replay: str
) -> None:
    """Written at the tip on a line a later commit changed: folding it would drag that commit's work down."""
    adds, shouts = _notes_chain(stack_repo)
    head = git_out("rev-parse", "HEAD", cwd=stack_repo)
    (stack_repo / "notes.txt").write_text(_NOTES.replace("five", "FIVE!"), encoding="utf-8")
    code, out, err = run_cli(stack_repo, ger_fix_main, ["-a", adds], monkeypatch)
    assert code != 0 and out == ""
    assert (
        f'would not fold cleanly into {adds} "notes: add": its change to notes.txt conflicts with what {shouts} change'
        in err
    )
    assert f"`ger edit {adds}`" in err and f"`ger fix --force -a {adds}`" in err
    assert git_out("rev-parse", "HEAD", cwd=stack_repo) == head, "no fixup made"
    assert git("stash", "list", cwd=stack_repo).stdout == "", "the check left no stash behind"

    code, _out, err = run_cli(stack_repo, ger_fix_main, ["-a", "--force", adds], monkeypatch)
    assert code == 0, err
    assert "folds cleanly" not in err
    assert git_out("log", "-1", "--format=%s", cwd=stack_repo) == "fixup! notes: add"


def test_a_fixup_that_folds_cleanly_says_so(stack_repo: Path, monkeypatch: pytest.MonkeyPatch, replay: str) -> None:
    adds, _shouts = _notes_chain(stack_repo)
    (stack_repo / "notes.txt").write_text(_NOTES.replace("one", "ONE").replace("five", "FIVE"), encoding="utf-8")
    git("add", "notes.txt", cwd=stack_repo)
    code, _out, err = run_cli(stack_repo, ger_fix_main, ["--json", adds], monkeypatch)
    assert code == 0, err
    assert '"folds_cleanly": true' in _out
    git("reset", "-q", "--soft", "HEAD~1", cwd=stack_repo)
    code, _out, err = run_cli(stack_repo, ger_fix_main, [adds], monkeypatch)
    assert code == 0, err
    assert f"it folds cleanly into {adds}; next: squash it with `ger rebase --autosquash`" in err


def test_a_later_commit_that_no_longer_applies_is_named(
    stack_repo: Path, monkeypatch: pytest.MonkeyPatch, replay: str
) -> None:
    """The fix applies to its target, but a commit above it then conflicts: that commit is named."""
    adds, shouts = _notes_chain(stack_repo)
    (stack_repo / "notes.txt").write_text(_NOTES, encoding="utf-8")
    git("commit", "-q", "-am", "notes: quiet again", cwd=stack_repo)
    (stack_repo / "notes.txt").write_text(_NOTES.replace("five", "5"), encoding="utf-8")
    code, _out, err = run_cli(stack_repo, ger_fix_main, ["-a", adds], monkeypatch)
    assert code != 0
    assert f'into {adds} "notes: add": once it is in, {shouts} "notes: shout two" no longer applies' in err
    assert "(conflict in notes.txt)" in err


def test_fix_fold_folds_it_at_once(stack_repo: Path, monkeypatch: pytest.MonkeyPatch, replay: str) -> None:
    adds, _shouts = _notes_chain(stack_repo)
    count = len(git_out("rev-list", "@{u}..HEAD", cwd=stack_repo).split())
    (stack_repo / "notes.txt").write_text(_NOTES.replace("one", "ONE").replace("five", "FIVE"), encoding="utf-8")
    (stack_repo / "a.txt").write_text("left as it was, unstaged\n", encoding="utf-8")
    git("add", "notes.txt", cwd=stack_repo)
    code, out, err = run_cli(stack_repo, ger_fix_main, ["--fold", adds], monkeypatch)
    assert code == 0, err
    assert out.startswith("folded into ") and "notes: add (1 commit above it rewritten)" in out
    assert len(git_out("rev-list", "@{u}..HEAD", cwd=stack_repo).split()) == count, "nothing left as a fixup"
    assert git_out("show", "HEAD~1:notes.txt", cwd=stack_repo).splitlines()[0] == "ONE"
    assert (stack_repo / "a.txt").read_text(encoding="utf-8") == "left as it was, unstaged\n"


@pytest.mark.parametrize(
    ("stdout", "made"),
    [
        (
            "[feature 7e3b16f] fixup! Extract command routing\n 1 file changed\n",
            "7e3b16f fixup! Extract command routing",
        ),
        ("[detached HEAD abc1234] fixup! x [y]\n", "abc1234 fixup! x [y]"),
        ("[main (root-commit) 0123abcd] first\n", "0123abcd first"),
        ("something else\n", None),
        ("", None),
    ],
)
def test_the_fixup_made_is_read_from_git_commits_summary_line(stdout: str, made: str | None) -> None:
    """What ``git log -1 --format='%h %s'`` would say, without asking: ``None`` sends ger fix to ask."""
    from gerrit_workflow_tools.cli.commands.fix import _made

    assert _made(stdout) == made
